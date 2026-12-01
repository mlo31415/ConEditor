# CE-7: EditConInstancePage must only set the row's Name/URL when the con page was actually UPLOADED
# this dialog session -- never from merely opening the dialog to browse. A stub dialog stands in for the
# real ConInstanceDialogClass so we can control the "was it uploaded?" flag and the name box. No network.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:          # minimal: only what ConSeriesFrame construction touches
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
CF.ProgressMessage2=FakePM; CS.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK

from ConSeries import Con

# ---- a stub standing in for ConInstanceDialogClass ----
# Behaviour is driven by two module-level knobs set per test: will it report an upload, and
# what will the (possibly user-edited) name box say when the dialog closes.
dlgCtl={"uploaded": False, "nameOnClose": None, "rollup": (0, 0)}
class FakeDlg:
    def __init__(self, *a, **k):
        self.ReturnMessage=""
        self._topText=""
        self.ConInstanceName=""
        self.ConInstanceFancyURL=""
        self.ConInstanceDates=""
        self.SiblingCons=[]
        self._moveToConNext=""
    # ConInstanceTopText is a property in the real dialog (read .strip(), then set)
    @property
    def ConInstanceTopText(self): return self._topText
    @ConInstanceTopText.setter
    def ConInstanceTopText(self, v): self._topText=v
    def MarkAsSaved(self): pass
    def RefreshWindow(self): pass
    def ShowModal(self):
        if dlgCtl["nameOnClose"] is not None:       # simulate the user editing the name box
            self.ConInstanceName=dlgCtl["nameOnClose"]
        return wx.ID_OK
    @property
    def Uploaded(self): return dlgCtl["uploaded"]
    def RollupDoneVersions(self): return dlgCtl["rollup"]
    def Destroy(self): pass
CS.ConInstanceDialogClass=FakeDlg

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

def NewFrame(rows):
    FakeFTP.files={"/SeriesA/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}
    FakeFTP.cwd="/"
    f=CS.ConSeriesFrame("", "SeriesA", ["SeriesA"], show=False)
    f.Datasource.Rows=rows
    f.RefreshWindow=lambda *a, **k: None
    f.uploads={"n": 0}
    f.UploadConSeries=lambda *a, **k: (f.uploads.__setitem__("n", f.uploads["n"]+1), True)[1]
    return f

# ================= 1: page-less con (URL=""), browsed WITHOUT uploading -> stays page-less =================
dlgCtl.update(uploaded=False, nameOnClose=None, rollup=(0, 0))
f=NewFrame([Con(Name="Alpha", URL=""), Con(Name="Beta", URL="index.html")])
f.EditConInstancePage(0)
Check("no-upload browse of a page-less con leaves URL empty (was wrongly set to index.html)", f.Datasource.Rows[0].URL == "")
Check("no-upload browse leaves the name unchanged", f.Datasource.Rows[0].Name == "Alpha")
Check("no-upload browse does not trigger a series-page upload", f.uploads["n"] == 0)

# ================= 2: page-less con, this time UPLOADED -> gains a local page =================
dlgCtl.update(uploaded=True, nameOnClose=None, rollup=(0, 0))
f=NewFrame([Con(Name="Alpha", URL=""), Con(Name="Beta", URL="index.html")])
f.EditConInstancePage(0)
Check("after a real upload the page-less con is now linked locally", f.Datasource.Rows[0].URL == "index.html")
Check("after a real upload the name is kept", f.Datasource.Rows[0].Name == "Alpha")

# ================= 3: existing-page con, name box edited but NOT uploaded -> no silent rename =================
dlgCtl.update(uploaded=False, nameOnClose="Alpha RENAMED", rollup=(0, 0))
f=NewFrame([Con(Name="Alpha", URL="index.html"), Con(Name="Beta", URL="index.html")])
f.EditConInstancePage(0)
Check("an edited name box without an upload does NOT rename the row", f.Datasource.Rows[0].Name == "Alpha")
Check("...and the URL is untouched", f.Datasource.Rows[0].URL == "index.html")

# ================= 4: a blank (padded) line, closed WITHOUT uploading -> stays blank =================
dlgCtl.update(uploaded=False, nameOnClose="NewCon", rollup=(0, 0))
f=NewFrame([Con(Name="Alpha", URL="index.html"), Con(Name="", URL="")])    # row 1 is the blank new-line
f.EditConInstancePage(1, Create=True)
Check("no-upload create leaves the blank row blank (no name/URL written)",
      f.Datasource.Rows[1].Name == "" and f.Datasource.Rows[1].URL == "")

# ================= 5: a blank line, this time UPLOADED -> it becomes a real con =================
dlgCtl.update(uploaded=True, nameOnClose="NewCon", rollup=(0, 0))
f=NewFrame([Con(Name="Alpha", URL="index.html"), Con(Name="", URL="")])
f.EditConInstancePage(1, Create=True)
Check("an uploaded create names the row from the dialog and links it locally",
      f.Datasource.Rows[1].Name == "NewCon" and f.Datasource.Rows[1].URL == "index.html")

# ================= 6: rollup version bump only happens on upload (and never IndexErrors when not) =================
dlgCtl.update(uploaded=True, nameOnClose=None, rollup=(5, 7))
f=NewFrame([Con(Name="Alpha", URL="index.html")])
f.Datasource.Rows[0].DoneCipVersion=0; f.Datasource.Rows[0].DonePdfVersion=0
f.EditConInstancePage(0)
Check("an upload with a higher roll-up marker bumps the row and re-uploads the series page",
      f.Datasource.Rows[0].DoneCipVersion == 5 and f.Datasource.Rows[0].DonePdfVersion == 7 and f.uploads["n"] == 1)

dlgCtl.update(uploaded=False, nameOnClose=None, rollup=(5, 7))
f=NewFrame([Con(Name="Alpha", URL="index.html")])
f.Datasource.Rows[0].DoneCipVersion=0; f.Datasource.Rows[0].DonePdfVersion=0
f.EditConInstancePage(0)
Check("no upload -> no roll-up bump and no series-page upload", f.Datasource.Rows[0].DoneCipVersion == 0 and f.uploads["n"] == 0)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
