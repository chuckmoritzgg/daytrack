"""Sets a new password for someone who forgot theirs: python -m app.passwd NAME"""
import getpass
import sys

from . import store

if len(sys.argv) != 2:
    sys.exit(__doc__)
new = getpass.getpass("New password: ")
if len(new) < 8:
    sys.exit("Use at least 8 characters.")
with store.db() as con:
    user = con.execute("SELECT id FROM users WHERE name=?", (sys.argv[1],)).fetchone()
    if not user:
        sys.exit("No account with that name.")
    con.execute("UPDATE users SET password=? WHERE id=?", (store.hasher.hash(new), user["id"]))
    con.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
print("Password changed.")
