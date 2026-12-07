# CE-33: Move to Different Con moves the row's CURRENT bytes and leaves no orphan in the source dir, whatever is pending.
import tempfile
from cefake import *
from ConInstance import ConInstanceRow

tmpdir=tempfile.mkdtemp()
def Local(name, text):
    p=os.path.join(tmpdir, name)
    with open(p, "w", encoding="utf-8") as f: f.write(text)
    return p

class FakeChoice:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ShowModal(self): return wx.ID_OK
    def GetSelection(self): return 0
CF.wx.SingleChoiceDialog=FakeChoice
CF.wxMessageBox=lambda *a, **k: wx.ID_OK

def Setup(server: dict, sitename: str, local: str|None, tgtName: str="Tgt", tgtFolder: str="Tgt"):
    Reset()
    FakeFTP.files.update(server)
    tgt=CI.ConInstance("/S", "S", tgtFolder); tgt.ConInstanceRows=[]
    assert tgt.Upload(tgtFolder)
    src=CI.ConInstance("/S", "S", "Con"); src.ConInstanceRows=[]
    assert src.Upload("Con")
    d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
    d.SiblingCons=[(tgtName, "", tgtFolder)]
    d.EndModal=lambda *a: None
    r=ConInstanceRow()
    r.SiteFilename=sitename; r.DisplayTitle=sitename
    if local: r.SourcePathname=local
    d.Datasource.Rows=[r]
    d._grid.clickedRow=0
    return d, r

def Move(d):
    msgboxes.clear()
    d.OnPopupMoveToDifferentCon(None)
    return getattr(d, "_moveToConNext", "") == "Tgt"

def SrcFiles(): return sorted(k for k in FakeFTP.files if k.startswith("/S/Con/") and k != "/S/Con/index.html")

d, r=Setup({"/S/Con/f.txt": "OLD"}, "f.txt", Local("f.txt", "NEW"))
d.conInstanceDeltaTracker.Replace(r, "f.txt")
ok=Move(d)
Check("replace: move succeeded", ok)
Check("replace: target gets the NEW bytes", FakeFTP.files.get("/S/Tgt/f.txt") == "NEW")
Check("replace: old server copy removed from the source dir (no orphan)", SrcFiles() == [])
Check("replace: no deltas left queued", d.conInstanceDeltaTracker.Deltas == [])

d, r=Setup({"/S/Con/old.txt": "X"}, "new.txt", None)
d.conInstanceDeltaTracker.Rename(r, "old.txt")
ok=Move(d)
Check("rename: move succeeded", ok)
Check("rename: target gets the file under its new name", FakeFTP.files.get("/S/Tgt/new.txt") == "X")
Check("rename: original removed from the source dir", SrcFiles() == [])

d, r=Setup({"/S/Con/old.txt": "OLD"}, "new.txt", Local("new.txt", "NEW"))
d.conInstanceDeltaTracker.Rename(r, "old.txt")
d.conInstanceDeltaTracker.Replace(r, "new.txt")
ok=Move(d)
Check("rename+replace: target gets the NEW bytes", ok and FakeFTP.files.get("/S/Tgt/new.txt") == "NEW")
Check("rename+replace: original (old name) removed from the source dir", SrcFiles() == [])

d, r=Setup({}, "a.txt", Local("a.txt", "ADD"))
d.conInstanceDeltaTracker.Add(r)
ok=Move(d)
Check("add: target gets the local file, source dir empty", ok and FakeFTP.files.get("/S/Tgt/a.txt") == "ADD" and SrcFiles() == [])

d, r=Setup({"/S/Con/s.txt": "SRV"}, "s.txt", None)
ok=Move(d)
Check("plain: server file moved, source dir empty", ok and FakeFTP.files.get("/S/Tgt/s.txt") == "SRV" and SrcFiles() == [])
Check("plain: target page lists the moved row", "s.txt" in FakeFTP.files.get("/S/Tgt/index.html", ""))

# A target whose folder differs from its Display Name: the files and the row go to its folder.
d, r=Setup({"/S/Con/s.txt": "SRV"}, "s.txt", None, tgtName="Tgt: Long", tgtFolder="TgtDir")
d.OnPopupMoveToDifferentCon(None)
Check("differing folder: file moved into the target's folder", FakeFTP.files.get("/S/TgtDir/s.txt") == "SRV" and SrcFiles() == [])
Check("differing folder: target page lists the moved row", "s.txt" in FakeFTP.files.get("/S/TgtDir/index.html", ""))
Check("differing folder: nothing written to a folder named after the Display Name", not any(k.startswith("/S/Tgt: Long/") for k in FakeFTP.files))
Check("differing folder: the target is opened next by its Display Name", d._moveToConNext == "Tgt: Long")

Done()
