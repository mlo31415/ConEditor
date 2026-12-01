# CE-9: ConInstanceDeltaTracker merges must key on the row OBJECT (identity), not DisplayTitle/SourcePathname.
#  1) Delete cancels the correct row's pending add (not another row that happens to share a title).
#  2) a rename of a rename merges into ONE rename keeping the ORIGINAL server name (the second no longer fails).
#  3) a replace over a pending rename keeps the rename AND uploads the new file (the upload is not dropped).
# Direct unit tests of the tracker; no network, no window.
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx
app=wx.App()
from ConInstance import ConInstanceRow
from ConInstanceDeltaTracker import ConInstanceDeltaTracker

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

def Row(site, title=None, src=""):
    r=ConInstanceRow(); r.SiteFilename=site; r.DisplayTitle=title if title is not None else site; r.SourcePathname=src
    return r

def verbs(t): return [d.Verb for d in t.Deltas]
def forrow(t, r): return [d for d in t.Deltas if d.Con is r]

# ===== 1: Delete cancels the RIGHT row's add, even when two adds share a DisplayTitle =====
t=ConInstanceDeltaTracker()
a=Row("a.pdf", title="Program"); b=Row("b.pdf", title="Program")   # same DisplayTitle, different rows
t.Add(a); t.Add(b)
t.Delete(b)
Check("deleting a just-added row cancels exactly that row's add", len(forrow(t, b)) == 0)
Check("...and leaves the other same-titled add intact", len(forrow(t, a)) == 1 and t.Deltas[0].Con is a)
Check("no delete was queued for a row that was only ever a pending add", "delete" not in verbs(t))

# ===== 2: deleting a row that is already on the server queues a delete =====
t=ConInstanceDeltaTracker()
s=Row("server.pdf")
t.Delete(s)
Check("deleting a server row queues a delete", verbs(t) == ["delete"] and t.Deltas[0].Con is s)

# ===== 3: rename of a rename merges into ONE rename keeping the ORIGINAL server name =====
t=ConInstanceDeltaTracker()
r=Row("A.pdf")
r.SiteFilename="B.pdf"; t.Rename(r, "A.pdf")      # user renamed A -> B (server still has A)
r.SiteFilename="C.pdf"; t.Rename(r, "B.pdf")      # then B -> C
ren=[d for d in t.Deltas if d.Verb == "rename"]
Check("two renames of one row collapse to a single rename delta", len(ren) == 1)
Check("the surviving rename keeps the ORIGINAL server name as Oldname (A.pdf)", ren[0].Oldname == "A.pdf")
Check("the surviving rename targets the latest name (row SiteFilename C.pdf)", ren[0].Con.SiteFilename == "C.pdf")

# ===== 4: rename of a not-yet-uploaded add adds NO rename; the add carries the new name =====
t=ConInstanceDeltaTracker()
n=Row("new.pdf", src="/local/new.pdf")
t.Add(n)
n.SiteFilename="renamed.pdf"; t.Rename(n, "new.pdf")
Check("renaming a pending add does not add a rename delta", verbs(t) == ["add"])
Check("the add still points at the row, which now carries the new name", t.Deltas[0].Con is n and n.SiteFilename == "renamed.pdf")

# ===== 5: replace over a pending rename KEEPS the rename and ALSO queues the replace (upload not dropped) =====
t=ConInstanceDeltaTracker()
r=Row("A.pdf")
r.SiteFilename="B.pdf"; t.Rename(r, "A.pdf")      # pending rename A -> B
r.SourcePathname="/local/newB.pdf"; t.Replace(r, r.SiteFilename)   # now replace B's bytes
Check("the rename survives (server file still gets moved to the new name first)", "rename" in verbs(t))
Check("a replace is queued too, so the new file IS uploaded (not dropped)", "replace" in verbs(t))
ren=[d for d in t.Deltas if d.Verb == "rename"][0]
Check("the kept rename still carries the original server name", ren.Oldname == "A.pdf")

# ===== 6: replace over a pending add just updates the add (no new delta) =====
t=ConInstanceDeltaTracker()
n=Row("new.pdf", src="/local/new.pdf")
t.Add(n)
n.SourcePathname="/local/newer.pdf"; t.Replace(n, n.SiteFilename)
Check("replacing a pending add's file adds no delta (the add uploads the updated file)", verbs(t) == ["add"])
Check("the add now carries the updated local path", t.Deltas[0].Con.SourcePathname == "/local/newer.pdf")

# ===== 7: replacing twice does not pile up duplicate replace deltas =====
t=ConInstanceDeltaTracker()
s=Row("server.pdf")
s.SourcePathname="/local/v1.pdf"; t.Replace(s, "server.pdf")
s.SourcePathname="/local/v2.pdf"; t.Replace(s, "server.pdf")
Check("a second replace of the same row does not add a duplicate delta", verbs(t) == ["replace"])
Check("the single replace carries the newest local file", t.Deltas[0].Con.SourcePathname == "/local/v2.pdf")

# ===== 8: rename OVER a pending replace inserts the rename BEFORE the replace (correct order) =====
t=ConInstanceDeltaTracker()
r=Row("A.pdf")
r.SourcePathname="/local/newA.pdf"; t.Replace(r, "A.pdf")      # replace A's bytes (server still named A)
r.SiteFilename="C.pdf"; t.Rename(r, "A.pdf")                   # then rename A -> C
Check("replace-then-rename yields rename THEN replace, in that order", verbs(t) == ["rename", "replace"])
ren=[d for d in t.Deltas if d.Verb == "rename"][0]
Check("the inserted rename moves the original server name to the new name", ren.Oldname == "A.pdf" and ren.Con.SiteFilename == "C.pdf")

# ===== 9: deleting a row with a pending rename drops the rename and deletes the ORIGINAL name =====
t=ConInstanceDeltaTracker()
r=Row("A.pdf")
r.SiteFilename="B.pdf"; t.Rename(r, "A.pdf")      # pending rename A -> B (server still has A)
t.Delete(r)
Check("delete-after-rename leaves only a delete (the rename is dropped)", verbs(t) == ["delete"])
Check("...and the delete targets the ORIGINAL server name (A.pdf), via Oldname", t.Deltas[0].Oldname == "A.pdf")

# ===== 10: deleting a row with a pending replace drops the replace (no upload-then-delete) =====
t=ConInstanceDeltaTracker()
r=Row("A.pdf", src="/local/newA.pdf")
t.Replace(r, "A.pdf")                              # pending replace (server keeps the name A)
t.Delete(r)
Check("delete-after-replace leaves only a delete (the wasted upload is dropped)", verbs(t) == ["delete"])
Check("...and the delete uses the row's SiteFilename (Oldname empty)", t.Deltas[0].Oldname == "" and t.Deltas[0].Con.SiteFilename == "A.pdf")

# ===== 11 (end to end): delete-after-rename actually removes the original file on the server =====
import re as _re
def _Norm(p):
    p=_re.sub("/+", "/", "/"+p); return p if p == "/" else p.rstrip("/")
class FakeFTP:
    files: dict={}; cwd: str="/"
    def _Abs(self, p): return _Norm(p) if p.startswith("/") else _Norm(FakeFTP.cwd+"/"+p)
    def SetDirectory(self, d, Create=False):
        if d: FakeFTP.cwd=self._Abs(d)
        return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p): return self._Abs(p) in FakeFTP.files
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        self.SetDirectory(directory); return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[_Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s; return True
    def DeleteFile(self, fname):
        p=self._Abs(fname)
        if p in FakeFTP.files:
            del FakeFTP.files[p]; return True
        return False
    def BackupServerFile(self, p): return True
    def MKD(self, p): return True
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF, ConSeriesFrame as CS
for mod in (CI, CT, CF, CS):
    mod.FTP=FakeFTP
class _PM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=_PM

# Build a con "Alpha" with one file row "A.pdf" on the server, and the file itself.
FakeFTP.files={}; FakeFTP.cwd="/"
ci=CI.ConInstance("/SeriesA", "SeriesA", "Alpha")
fr=CI.ConInstanceRow(); fr.DisplayTitle="A"; fr.SiteFilename="A.pdf"; fr.Size=0.1; fr.Pages=1
ci.ConInstanceRows=[fr]
assert ci.Upload("Alpha"), "could not build the con"
FakeFTP.files["/SeriesA/Alpha/A.pdf"]="%PDF-A"

d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)
d.ConInstanceName="Alpha"
row=next(r for r in d.Datasource.Rows if not r.IsTextRow and not r.IsLinkRow and not r.IsSubPageRow and r.SiteFilename == "A.pdf")
row.SiteFilename="C.pdf"; d.conInstanceDeltaTracker.Rename(row, "A.pdf")   # rename A -> C
d.conInstanceDeltaTracker.Delete(row)                                      # then delete the row
d.UploadConInstanceFiles(_PM())
Check("end to end: the ORIGINAL server file A.pdf was deleted", "/SeriesA/Alpha/A.pdf" not in FakeFTP.files)
Check("end to end: no stray C.pdf was created on the server", "/SeriesA/Alpha/C.pdf" not in FakeFTP.files)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
