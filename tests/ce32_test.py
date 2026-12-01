# CE-32: Move to Sub-Page moves the row's CURRENT bytes and leaves nothing behind, whatever changes are pending.
import tempfile
from cefake import *
from ConInstance import ConInstanceRow

tmpdir=tempfile.mkdtemp()
def Local(name, text):
    p=os.path.join(tmpdir, name)
    with open(p, "w", encoding="utf-8") as f: f.write(text)
    return p

def Setup(server: dict, sitename: str, local: str|None):
    Reset()
    FakeFTP.files.update(server)
    FakeFTP.dirs.add("/S/Con/Sub")
    d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
    r=ConInstanceRow()
    r.SiteFilename=sitename; r.DisplayTitle=sitename
    if local: r.SourcePathname=local
    d.Datasource.Rows=[r]
    return d, r

def Move(d, r):
    ok=d._MoveFileToSubPage(r, "/S/Con", "/S/Con/Sub", "Sub", "Sub")
    d.Datasource.Rows.remove(r)
    d.UploadConInstanceFiles(FakePM())        # what the caller's page re-upload does with the queued deltas
    return ok

def ConFiles(): return sorted(k for k in FakeFTP.files if k.startswith("/S/Con/") and not k.startswith("/S/Con/Sub/"))

# a) pending replace: the NEW local bytes move; the old server copy is removed; nothing re-uploaded to the parent
d, r=Setup({"/S/Con/f.txt": "OLD"}, "f.txt", Local("f.txt", "NEW"))
d.conInstanceDeltaTracker.Replace(r, "f.txt")
ok=Move(d, r)
Check("replace: move succeeded", ok)
Check("replace: sub-page gets the NEW bytes", FakeFTP.files.get("/S/Con/Sub/f.txt") == "NEW")
Check("replace: nothing left in the parent dir", ConFiles() == [])
Check("replace: no deltas left queued", d.conInstanceDeltaTracker.Deltas == [])

# b) pending rename: the file is fetched from its ORIGINAL server name and moved under the new name
d, r=Setup({"/S/Con/old.txt": "X"}, "new.txt", None)
d.conInstanceDeltaTracker.Rename(r, "old.txt")
ok=Move(d, r)
Check("rename: move succeeded", ok)
Check("rename: sub-page gets the file under its new name", FakeFTP.files.get("/S/Con/Sub/new.txt") == "X")
Check("rename: nothing left in the parent dir", ConFiles() == [])

# c) rename then replace: NEW bytes move; the original (old name) is removed
d, r=Setup({"/S/Con/old.txt": "OLD"}, "new.txt", Local("new.txt", "NEW"))
d.conInstanceDeltaTracker.Rename(r, "old.txt")
d.conInstanceDeltaTracker.Replace(r, "new.txt")
ok=Move(d, r)
Check("rename+replace: sub-page gets the NEW bytes", ok and FakeFTP.files.get("/S/Con/Sub/new.txt") == "NEW")
Check("rename+replace: nothing left in the parent dir", ConFiles() == [])

# d) pending add: local bytes move; nothing on the server to remove
d, r=Setup({}, "a.txt", Local("a.txt", "ADD"))
d.conInstanceDeltaTracker.Add(r)
ok=Move(d, r)
Check("add: sub-page gets the local file, parent dir empty", ok and FakeFTP.files.get("/S/Con/Sub/a.txt") == "ADD" and ConFiles() == [])

# e) nothing pending: the server file moves
d, r=Setup({"/S/Con/s.txt": "SRV"}, "s.txt", None)
ok=Move(d, r)
Check("plain: server file moved, parent dir empty", ok and FakeFTP.files.get("/S/Con/Sub/s.txt") == "SRV" and ConFiles() == [])

Done()
