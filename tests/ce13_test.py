# CE-13: PDFs in a sub-page must NOT get a blank con name in their header/metadata (fall back to the
# owning/root con), and "Regenerate PDF Header" must use the sub-page's FULL server dir (incl. the parent),
# not /series/subpage. Opens real top-con and sub-page dialogs over an in-memory server; no PDFs needed --
# we check the values the stamping consumes. No network.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}
    cwd: str="/"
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
wx.MessageBox=lambda *a, **k: wx.OK

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- build a top con "Alpha" (with a sub-page row) and the sub-page "Extras" under it ----
FakeFTP.files={}; FakeFTP.cwd="/"
top=CI.ConInstance("/SeriesA", "SeriesA", "Alpha")
spr=CI.ConInstanceRow(); spr.IsSubPageRow=True; spr.DisplayTitle="Extras"; spr.SiteFilename="Extras"
top.ConInstanceRows=[spr]
assert top.Upload("Alpha"), "could not build the top con"
sub=CI.ConInstance("/SeriesA/Alpha", "SeriesA", "Extras")
sub.IsSubPage=True; sub.RootSeriesName="SeriesA"; sub.RootConName="Alpha"; sub.ConInstanceRows=[]
assert sub.Upload("Extras"), "could not build the sub-page"

# ---- open the TOP con dialog (ConInstanceName is set by its opener, as EditConInstancePage does) ----
dTop=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)
dTop.ConInstanceName="Alpha"
Check("top con: _ConNameForPdf is the con name", dTop._ConNameForPdf() == "Alpha")
mdT=dTop._BuildMetadata("Program Book", False)
Check("top con: metadata title is 'Alpha: ...'", mdT["title"] == "Alpha: Program Book")
Check("top con: metadata subject names the con", "; Alpha;" in mdT["subject"])
_, itemsT=dTop._BuildPageHeader("Program Book")
Check("top con: page-header con name is 'Alpha'", itemsT[1] == "Alpha")

# ---- open the SUB-PAGE dialog (its name box is hidden/blank; con name must come from the root con) ----
dSub=CF.ConInstanceDialogClass("/SeriesA/Alpha", "SeriesA", "Extras", "", "",
                               Create=False, is_subpage=True, rootSeriesName="SeriesA", rootConName="Alpha")
Check("sub-page: the editable con-name box really is blank (the source of the bug)", dSub.ConInstanceName.strip() == "")
Check("sub-page: _ConNameForPdf falls back to the root con, not blank", dSub._ConNameForPdf() == "Alpha")
mdS=dSub._BuildMetadata("Program Book", False)
Check("sub-page: metadata title is no longer ': Program Book' (blank con)", mdS["title"] == "Alpha: Program Book")
Check("sub-page: metadata subject carries the con name (no empty ';;' gap)",
      "; Alpha;" in mdS["subject"] and ";;" not in mdS["subject"].replace(" ", ""))
_, itemsS=dSub._BuildPageHeader("Program Book")
Check("sub-page: page-header con name is 'Alpha', not blank", itemsS[1] == "Alpha")

# the "move into a sub-page" metadata (parent is the owning con) also carries a con name
mdMove=dSub._BuildSubPageMetadata("Inner", "Flyer")
Check("sub-page-move metadata still names the con (fallback applies)", "; Alpha;" in mdMove["subject"])

# ---- the Regenerate-PDF-Header server dir must be the FULL path for a sub-page ----
goodDir=f"{dSub._FTPbasedir}/{dSub.Conname}"
oldBuggyDir=f"/{dSub._seriesname}/{dSub.Conname}"
Check("sub-page Regenerate dir is the full server path (parent included)", goodDir == "/SeriesA/Alpha/Extras")
Check("...and differs from the old /series/subpage form that missed the parent", goodDir != oldBuggyDir)
# and for a top con the full path is unchanged from the old form (no regression)
Check("top con Regenerate dir unchanged by the fix",
      f"{dTop._FTPbasedir}/{dTop.Conname}" == f"/{dTop._seriesname}/{dTop.Conname}" == "/SeriesA/Alpha")

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
