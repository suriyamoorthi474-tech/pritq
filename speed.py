import time
from dotenv import load_dotenv
load_dotenv()
from database import db

with db() as c:
    c.execute("SELECT 1")
for i in range(5):
    t = time.time()
    with db() as c:
        c.execute("SELECT 1").fetchone()
    print(round((time.time() - t) * 1000), "ms")