import base64
from io import BytesIO
import os
import time
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from PIL import Image
import app as module
import genai
from imaging import MAX_BYTES, InvalidPhoto, make_thumbnail
from stores import get_store

TOKEN='test-only-token-of-at-least-24-characters'

def picture(width=1000,height=500):
    out=BytesIO();Image.new('RGB',(width,height),(220,40,80)).save(out,'PNG');return out.getvalue()

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('PHOTO_BACKEND','memory')
    monkeypatch.setenv('LAB_ACCESS_TOKEN',TOKEN)
    monkeypatch.setenv('GENAI_ENABLED','false')
    monkeypatch.setenv('BEDROCK_MODEL_ID','fake-model-for-tests')
    get_store.cache_clear()
    with TestClient(module.app) as c:yield c
    get_store.cache_clear()

def upload(c,**extra):
    return c.post('/upload',headers={'X-Lab-Token':TOKEN},json={'image_base64':base64.b64encode(picture()).decode(),**extra})

def test_complete_private_photo_roundtrip(client):
    r=upload(client);assert r.status_code==201
    item=r.json();assert item['thumbnail_width']==512 and item['thumbnail_height']==256
    store=get_store();assert len(store.objects)==2
    assert store.get_object(item['original_key'])==picture()
    h={'X-Lab-Token':TOKEN}
    assert client.get('/photos/'+item['id'],headers=h).json()['sha256']==item['sha256']
    thumb=client.get('/photos/'+item['id']+'/thumbnail',headers=h)
    assert thumb.status_code==200 and thumb.content[:8]==b'\x89PNG\r\n\x1a\n'
    assert client.get('/photos/'+item['id']+'/thumbnail').status_code==401

def test_public_page_and_health_do_not_need_token(client):
    assert client.get('/').status_code==200
    health=client.get('/health').json()
    assert health['backend']=='memory' and health['version']=='v3'
    assert health['grayscale_enabled'] is True and health['genai_enabled'] is False

def test_wrong_or_missing_token_is_rejected(client):
    assert client.post('/upload',json={}).status_code==401
    assert client.post('/upload',json={},headers={'X-Lab-Token':'wrong'}).status_code==401

def test_missing_configuration_fails_closed(client,monkeypatch):
    monkeypatch.delenv('LAB_ACCESS_TOKEN')
    assert client.post('/upload',json={}).status_code==503

def test_non_image_and_malformed_json(client):
    h={'X-Lab-Token':TOKEN}
    assert client.post('/upload',json={'image_base64':'not base64'},headers=h).status_code==400
    assert client.post('/upload',json={'image_base64':base64.b64encode(b'hello').decode()},headers=h).status_code==400
    assert client.post('/upload',json=[],headers=h).status_code==400

def test_request_body_is_bounded(client):
    assert client.post('/upload',content=b'x'*(3*1024*1024+1),headers={'X-Lab-Token':TOKEN}).status_code==413

def test_decoded_image_size_is_bounded():
    with pytest.raises(InvalidPhoto):make_thumbnail(b'x'*(MAX_BYTES+1))

def test_grayscale_version_gate_and_colour_preservation(client):
    r=upload(client,grayscale=True)
    if not module.FEATURE_GRAYSCALE:
        assert r.status_code==400
    else:
        assert r.status_code==201
        store=get_store();record=r.json()
        original=Image.open(BytesIO(store.get_object(record['original_key']))).getpixel((0,0))
        processed=Image.open(BytesIO(store.get_object(record['thumbnail_key']))).getpixel((0,0))
        assert len(set(original))>1 and len(set(processed))==1

def test_expired_record_not_served(client):
    record=upload(client).json();store=get_store();record['expiresAt']=int(time.time())-1;store.put_record(record)
    assert client.get('/photos/'+record['id'],headers={'X-Lab-Token':TOKEN}).status_code==404

def test_storage_failure_is_not_reported_as_success(client,monkeypatch):
    monkeypatch.setattr(get_store(),'put_record',Mock(side_effect=RuntimeError('test storage outage')))
    assert upload(client).status_code==502

def test_no_genai_call_on_upload(client,monkeypatch):
    calls=[]
    monkeypatch.setattr(genai,'analyse_image',lambda data: calls.append(data) or 'fake analysis')
    assert 'analysis' not in upload(client).json()
    assert calls==[]


def enable_genai(monkeypatch,fake):
    monkeypatch.setenv('GENAI_ENABLED','true')
    monkeypatch.setattr(genai,'analyse_image',fake)

def test_analyse_requires_token_existing_unexpired_photo(client,monkeypatch):
    enable_genai(monkeypatch,lambda data:'fake analysis')
    item=upload(client).json();h={'X-Lab-Token':TOKEN}
    assert client.post('/photos/'+item['id']+'/analyse').status_code==401
    assert client.post('/photos/'+item['id']+'/analyse',headers={'X-Lab-Token':'wrong'}).status_code==401
    missing='00000000-0000-4000-8000-000000000000'
    assert client.post('/photos/'+missing+'/analyse',headers=h).status_code==404
    store=get_store();record=store.get_record(item['id'])
    record['expiresAt']=int(time.time())-1;store.put_record(record)
    assert client.post('/photos/'+item['id']+'/analyse',headers=h).status_code==404

def test_analyse_persists_and_repeat_uses_saved_result(client,monkeypatch):
    calls=[]
    def fake(data):
        calls.append(data);return 'A synthetic test picture.'
    enable_genai(monkeypatch,fake)
    item=upload(client).json();h={'X-Lab-Token':TOKEN}
    r=client.post('/photos/'+item['id']+'/analyse',headers=h)
    assert r.status_code==200
    assert r.json()['analysis']=='A synthetic test picture.'
    assert r.json()['analysis_model']=='fake-model-for-tests'
    assert len(calls)==1 and calls[0][:8]==b'\x89PNG\r\n\x1a\n'
    meta=client.get('/photos/'+item['id'],headers=h).json()
    assert meta['analysis']=='A synthetic test picture.'
    again=client.post('/photos/'+item['id']+'/analyse',headers=h)
    assert again.status_code==200 and again.json()['analysis']==meta['analysis']
    assert len(calls)==1  # repeat click reuses the saved result

def test_analyse_provider_failure_preserves_thumbnail(client,monkeypatch):
    def failing(data): raise RuntimeError('provider unavailable')
    enable_genai(monkeypatch,failing)
    item=upload(client).json();h={'X-Lab-Token':TOKEN}
    r=client.post('/photos/'+item['id']+'/analyse',headers=h)
    assert r.status_code==502
    assert 'analysis' not in client.get('/photos/'+item['id'],headers=h).json()
    thumb=client.get('/photos/'+item['id']+'/thumbnail',headers=h)
    assert thumb.status_code==200 and thumb.content[:8]==b'\x89PNG\r\n\x1a\n'
