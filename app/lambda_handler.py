import os
os.environ.setdefault('PHOTO_BACKEND','aws')
from mangum import Mangum
from app import app
handler=Mangum(app,lifespan='off')
