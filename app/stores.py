"""Storage adapters. No cloud requests occur at import time."""
from functools import lru_cache
import os
import time

class MissingPhoto(KeyError):
    pass

class MemoryStore:
    """Local demo/tests only; objects disappear when the process exits."""
    def __init__(self):
        self.objects, self.records = {}, {}
    def put_object(self, key, data, content_type):
        self.objects[key] = bytes(data)
    def get_object(self, key):
        if key not in self.objects: raise MissingPhoto(key)
        return self.objects[key]
    def put_record(self, record): self.records[record['id']] = dict(record)
    def get_record(self, id):
        if id not in self.records: raise MissingPhoto(id)
        return dict(self.records[id])

class AWSStore:
    def __init__(self):
        import boto3
        from botocore.config import Config
        cfg = Config(connect_timeout=5, read_timeout=15, retries={'max_attempts':2})
        self.s3 = boto3.client('s3', config=cfg)
        self.bucket = os.environ['PHOTO_BUCKET']
        self.table = boto3.resource('dynamodb', config=cfg).Table(os.environ['PHOTO_TABLE'])
    def put_object(self, key, data, content_type):
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data,
                           ContentType=content_type, ServerSideEncryption='AES256')
    def get_object(self, key):
        return self.s3.get_object(Bucket=self.bucket, Key=key)['Body'].read()
    def put_record(self, record): self.table.put_item(Item=record)
    def get_record(self, id):
        # Strongly consistent point read so immediate post-upload requests work.
        record = self.table.get_item(Key={'id':id}, ConsistentRead=True).get('Item')
        if not record: raise MissingPhoto(id)
        return record

class AzureStore:
    def __init__(self):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient
        from azure.cosmos import CosmosClient
        credential = DefaultAzureCredential()
        self.blobs = BlobServiceClient(os.environ['AZURE_STORAGE_ACCOUNT_URL'],
                     credential=credential).get_container_client(os.getenv('PHOTO_CONTAINER','photos'))
        self.cosmos = CosmosClient(os.environ['COSMOS_ENDPOINT'], credential=credential)
        self.container = self.cosmos.get_database_client(os.getenv('COSMOS_DATABASE','photolab')).get_container_client(os.getenv('COSMOS_CONTAINER','photos'))
    def put_object(self, key, data, content_type):
        from azure.storage.blob import ContentSettings
        self.blobs.upload_blob(key, data, overwrite=True,
            content_settings=ContentSettings(content_type=content_type))
    def get_object(self, key): return self.blobs.download_blob(key).readall()
    def put_record(self, record): self.container.upsert_item(record)
    def get_record(self, id):
        from azure.cosmos.exceptions import CosmosResourceNotFoundError
        try: return self.container.read_item(item=id, partition_key=id)
        except CosmosResourceNotFoundError as exc: raise MissingPhoto(id) from exc

def backend_name(): return os.getenv('PHOTO_BACKEND','memory')

@lru_cache(maxsize=1)
def get_store():
    constructors = {'memory':MemoryStore,'aws':AWSStore,'azure':AzureStore}
    return constructors[backend_name()]()

def check_record(record):
    if record.get('expiresAt',0) <= int(time.time()): raise MissingPhoto(record['id'])
    return record
