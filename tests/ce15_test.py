# CE-15: creating a sub-page whose folder ALREADY exists on the server must adopt the existing page, not
# overwrite it with a blank index.html. Covers both _CreatePendingSubPages (bulk, on upload) and
# _EnterSubPage (interactive). In-memory fake server; no network, no real window.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}; cwd: str="/"
    def _Abs(self, p): return Norm(p) if p.startswith("/") else Norm(FakeFTP.cwd+"/"+p)
    def SetDirectory(self, d, Create=False):
        if d: FakeFTP.cwd=self._Abs(d)
        return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p): return self._Abs(p) in FakeFTP.files
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        self.SetDirectory(directory); return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s; return True
    def BackupServerFile(self, p): return True
    def MKD(self, p): return True
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""

import wx
app=wx.App()
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF, ConSeriesFrame as CS
for mod in (CI, CT, CF, CS):
    mod.FTP=FakeFTP
class FakePM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=FakePM

boxes=[]
wx.MessageBox=lambda *a, **k: (boxes.append(a[0] if a else ""), wx.OK)[1]
CF.wxMessageBox=lambda *a, **k: (boxes.append(a[0] if a else ""), wx.OK)[1]
# Don't open a real sub-page window when _EnterSubPage opens the (existing) sub-page for editing.
CF.ConInstanceDialogClass.ShowModal=lambda self, *a, **k: wx.ID_CANCEL

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

def BuildAlpha():
    FakeFTP.files={}; FakeFTP.cwd="/"
    top=CI.ConInstance("/SeriesA", "SeriesA", "Alpha"); top.ConInstanceRows=[]
    assert top.Upload("Alpha"), "could not build Alpha"

def SeedExistingSubPage(folder, toptext):
    sub=CI.ConInstance("/SeriesA/Alpha", "SeriesA", folder)
    sub.IsSubPage=True; sub.RootSeriesName="SeriesA"; sub.RootConName="Alpha"
    sub.Toptext=toptext; sub.Credits=""; sub.ConInstanceRows=[]
    assert sub.Upload(folder), "could not seed existing sub-page"
    return FakeFTP.files[f"/SeriesA/Alpha/{folder}/index.html"]

def SubRow(name):
    r=CI.ConInstanceRow(); r.IsSubPageRow=True; r.DisplayTitle=name; r.SiteFilename=""
    return r

# ================= 1: _CreatePendingSubPages adopts an existing folder (no clobber) =================
BuildAlpha()
existing=SeedExistingSubPage("Extras", "ORIGINAL SUB-PAGE CONTENT")
d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)
row=SubRow("Extras")
d.Datasource.Rows=[row]
d._CreatePendingSubPages("Alpha")
Check("bulk-create: the existing sub-page page was NOT overwritten", FakeFTP.files["/SeriesA/Alpha/Extras/index.html"] == existing)
Check("bulk-create: the row was linked to the existing folder", row.SiteFilename == "Extras")

# ================= 2: _CreatePendingSubPages still creates a genuinely-new sub-page =================
BuildAlpha()
d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)
row=SubRow("Fresh")
d.Datasource.Rows=[row]
Check("precondition: the new sub-page folder does not exist yet", "/SeriesA/Alpha/Fresh/index.html" not in FakeFTP.files)
d._CreatePendingSubPages("Alpha")
Check("bulk-create: a brand-new sub-page page is written", "/SeriesA/Alpha/Fresh/index.html" in FakeFTP.files)
Check("bulk-create: the new row is linked", row.SiteFilename == "Fresh")

# ================= 3: _EnterSubPage adopts an existing folder silently (no prompt, no clobber) =================
BuildAlpha()
existing=SeedExistingSubPage("Extras", "ORIGINAL SUB-PAGE CONTENT 3")
d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)
d.ConInstanceName="Alpha"
row=SubRow("Extras")
d.Datasource.Rows=[row]
boxes.clear()
d._EnterSubPage(0)
Check("enter: the existing sub-page page was NOT overwritten", FakeFTP.files["/SeriesA/Alpha/Extras/index.html"] == existing)
Check("enter: the row was linked to the existing folder", row.SiteFilename == "Extras")
Check("enter: no 'No sub-page exists... create?' prompt was shown", not any("No sub-page exists" in b for b in boxes))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
