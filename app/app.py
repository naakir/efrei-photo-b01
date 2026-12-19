"""Photo Lab v3. A web page and a small authenticated HTTP API."""
import base64
import binascii
import hmac
import json
import logging
import os
from pathlib import Path
import time
import uuid
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
import genai
from imaging import MAX_BYTES, InvalidPhoto, make_thumbnail
from stores import MissingPhoto, backend_name, check_record, get_store

APP_VERSION = os.getenv('APP_VERSION','v3')

def genai_enabled():
    return os.getenv('GENAI_ENABLED','false').strip().lower() in {'1','true','yes','on'}
FEATURE_GRAYSCALE = True
app = FastAPI(title='EFREI Photo Lab', docs_url=None, redoc_url=None, openapi_url=None)
log = logging.getLogger('photolab')

def require_token(value):
    expected = os.getenv('LAB_ACCESS_TOKEN','')
    if len(expected)<24:
        raise HTTPException(503,'Configure a LAB_ACCESS_TOKEN of at least 24 characters.')
    if not value or not hmac.compare_digest(value,expected):
        raise HTTPException(401,'Missing or invalid X-Lab-Token.')

def photo_record(id):
    try:
        uuid.UUID(id)
        return check_record(get_store().get_record(id))
    except (ValueError, MissingPhoto): raise HTTPException(404,'Photo not found or expired.')

@app.get('/',response_class=HTMLResponse)
def home():
    return Path(__file__).with_name('index.html').read_text()

@app.get('/health')
def health():
    return {'status':'alive','version':APP_VERSION,'backend':backend_name(),
            'grayscale_enabled':FEATURE_GRAYSCALE,'genai_enabled':genai_enabled()}

@app.post('/upload',status_code=201)
async def upload(request: Request, x_lab_token: str | None = Header(default=None)):
    require_token(x_lab_token)
    # Base64+JSON adds ~33%; bound streamed input before JSON decoding.
    raw=bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>3*1024*1024: raise HTTPException(413,'Request too large.')
    try:
        payload=json.loads(raw)
        encoded=payload['image_base64']
        if not isinstance(encoded,str): raise ValueError('image must be base64 text')
        image=base64.b64decode(encoded,validate=True)
        grayscale=payload.get('grayscale',False)
        if not isinstance(grayscale,bool): raise ValueError('grayscale must be boolean')
        if grayscale and not FEATURE_GRAYSCALE:
            raise HTTPException(400,'Grayscale is introduced in v2.')
        thumbnail,details=make_thumbnail(image,grayscale)
    except HTTPException: raise
    except (KeyError,TypeError,ValueError,binascii.Error,InvalidPhoto) as exc:
        raise HTTPException(400,str(exc) if isinstance(exc,InvalidPhoto) else 'Invalid image request.') from exc
    id=str(uuid.uuid4()); now=int(time.time())
    suffix='jpg' if details['format']=='JPEG' else 'png'
    record=dict(id=id,createdAt=now,expiresAt=now+86400,ttl=86400,
        version=APP_VERSION,status='ready',original_key=f'originals/{id}.{suffix}',
        thumbnail_key=f'processed/{id}.png',**details)
    store=get_store()
    try:
        store.put_object(record['original_key'],image,'image/jpeg' if suffix=='jpg' else 'image/png')
        store.put_object(record['thumbnail_key'],thumbnail,'image/png')
        store.put_record(record)
    except Exception as exc:
        # Do not log keys, request payload or SDK exception bodies.
        log.error('storage_write_failed id=%s error_type=%s',id,type(exc).__name__)
        raise HTTPException(502,'Storage write failed; inspect the cloud logs and identity permissions.') from exc
    return record

@app.get('/photos/{id}')
def metadata(id: str,x_lab_token: str | None = Header(default=None)):
    require_token(x_lab_token)
    try: return photo_record(id)
    except HTTPException: raise
    except Exception as exc:
        log.error('storage_read_failed error_type=%s',type(exc).__name__)
        raise HTTPException(502,'Metadata read failed.') from exc

@app.get('/photos/{id}/thumbnail')
def thumbnail(id: str,x_lab_token: str | None = Header(default=None)):
    require_token(x_lab_token)
    try:
        record=photo_record(id)
        return Response(get_store().get_object(record['thumbnail_key']),media_type='image/png',
                        headers={'Cache-Control':'no-store'})
    except HTTPException: raise
    except Exception as exc:
        log.error('storage_read_failed error_type=%s',type(exc).__name__)
        raise HTTPException(502,'Image read failed.') from exc


@app.post('/photos/{id}/analyse')
def analyse(id: str, x_lab_token: str | None = Header(default=None)):
    require_token(x_lab_token)
    if not genai_enabled():
        raise HTTPException(503,'GenAI analysis is not enabled on this deployment.')
    try:
        record = photo_record(id)
    except HTTPException:
        raise
    except Exception as exc:
        log.error('storage_read_failed error_type=%s',type(exc).__name__)
        raise HTTPException(502,'Metadata read failed.') from exc
    if record.get('analysis'):
        return record
    store = get_store()
    try:
        thumbnail = store.get_object(record['thumbnail_key'])
    except Exception as exc:
        log.error('storage_read_failed error_type=%s',type(exc).__name__)
        raise HTTPException(502,'Image read failed.') from exc
    try:
        analysis = genai.analyse_image(thumbnail)
    except Exception as exc:
        # Controlled failure: photo and thumbnail stay stored and usable.
        log.error('genai_analysis_failed id=%s error_type=%s',id,type(exc).__name__)
        raise HTTPException(502,'GenAI analysis failed; the photo and thumbnail are unchanged.') from exc
    record = dict(record)
    record['analysis'] = analysis
    record['analysis_model'] = os.getenv('BEDROCK_MODEL_ID','')
    try:
        store.put_record(record)
    except Exception as exc:
        log.error('storage_write_failed id=%s error_type=%s',id,type(exc).__name__)
        raise HTTPException(502,'Analysis could not be saved.') from exc
    return record
