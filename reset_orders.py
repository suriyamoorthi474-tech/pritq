import os, time, sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "orders.db")
UPLOADS = os.path.join(BASE, "uploads")

if not os.path.exists(DB):
    raise SystemExit("orders.db kidaikkala")
if input("Ellaa orders-um delete aagum. DELETE nu type pannunga: ") != "DELETE":
    raise SystemExit("Cancel aachu")

con = sqlite3.connect(DB)

# mudhalla backup
backup = os.path.join(BASE, time.strftime("orders_backup_%Y%m%d_%H%M%S.db"))
copy = sqlite3.connect(backup)
con.backup(copy)
copy.close()

files = [r[0] for r in con.execute("SELECT stored FROM orders WHERE stored!=''")]
with con:
    con.execute("DELETE FROM orders")
con.close()

for name in files:
    path = os.path.join(UPLOADS, name)
    if os.path.isfile(path):
        os.remove(path)

print("Orders delete aachu. Backup:", backup)