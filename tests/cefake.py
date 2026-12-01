# Shared harness for the CE-27..CE-33 tests: in-memory fake FTP server, stub progress dialog, stub con-instance dialog.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}; cwd: str="/"; dirs: set=set(); renames: list=[]
    @staticmethod
    def _IsDir(p): return p == "/" or p in FakeFTP.dirs or any(k.startswith(p+"/") for k in FakeFTP.files)
    @staticmethod
    def _Abs(p): return Norm(p) if p.startswith("/") else Norm(FakeFTP.cwd+"/"+p)
    def SetDirectory(self, d, Create=False):
        if d is None or d == "": return True
        p=self._Abs(d)
        if not self._IsDir(p) and not Create: return False
        FakeFTP.cwd=p; return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p):
        p=self._Abs(p); return p in FakeFTP.files or self._IsDir(p)
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        if not self.SetDirectory(directory): return None
        return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s; return True
    def BackupServerFile(self, p): return True
    def MKD(self, p): FakeFTP.dirs.add(self._Abs(p)); return True
    def Rename(self, old, new):
        FakeFTP.renames.append((old, new))
        o=self._Abs(old); n=self._Abs(new)
        if not self._IsDir(o): return False
        for k in [k for k in FakeFTP.files if k.startswith(o+"/")]:
            FakeFTP.files[n+k[len(o):]]=FakeFTP.files.pop(k)
        return True
    def GetFile(self, directory, fname, localpath):
        if not self.SetDirectory(directory): return False
        p=self._Abs(fname)
        if p not in FakeFTP.files: return False
        with open(localpath, "w", encoding="utf-8") as f: f.write(FakeFTP.files[p])
        return True
    def PutFile(self, pathname, toname):
        with open(pathname, encoding="utf-8") as f: FakeFTP.files[self._Abs(toname)]=f.read()
        return True
    def DeleteFile(self, fname):        # like the real one: a missing file counts as deleted
        FakeFTP.files.pop(self._Abs(fname), None); return True
    def Nlst(self, d):
        p=self._Abs(d)
        return sorted({k[len(p)+1:].split("/")[0] for k in FakeFTP.files if k.startswith(p+"/")})
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""

def Reset():
    FakeFTP.files={}; FakeFTP.dirs=set(); FakeFTP.cwd="/"; FakeFTP.renames=[]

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
msgboxes=[]
def FakeMessageBox(*a, **k):
    msgboxes.append(a[0] if a else ""); return wx.OK
wx.MessageBox=FakeMessageBox
CS.wx.MessageBox=FakeMessageBox

from ConSeries import Con

# A stub standing in for ConInstanceDialogClass: "uploaded" says whether the user uploaded the page; when it
# did, the stub writes a real con page to the fake server (as the real dialog would).
dlgCtl={"uploaded": False}
class FakeDlg:
    def __init__(self, basedir, series, conname, prev, nxt, Create=False):
        self.ReturnMessage=""; self._topText=""; self.ConInstanceName=""; self.ConInstanceFancyURL=""
        self.ConInstanceDates=""; self.SiblingCons=[]; self._moveToConNext=""
        self._args=(basedir, series, conname, prev, nxt)
    @property
    def ConInstanceTopText(self): return self._topText
    @ConInstanceTopText.setter
    def ConInstanceTopText(self, v): self._topText=v
    def MarkAsSaved(self): pass
    def RefreshWindow(self): pass
    def ShowModal(self):
        if dlgCtl["uploaded"]:
            basedir, series, conname, prev, nxt=self._args
            ci=CI.ConInstance(basedir, series, conname); ci.ConInstanceRows=[]
            ci.PrevConInstanceName=prev or ""; ci.NextConInstanceName=nxt or ""
            assert ci.Upload(conname)
        return wx.ID_OK
    @property
    def Uploaded(self): return dlgCtl["uploaded"]
    def RollupDoneVersions(self): return (0, 0)
    def Destroy(self): pass
CS.ConInstanceDialogClass=FakeDlg

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

def Done():
    print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")

# Build series S with con rows (name, linked?) and upload a page for each linked con with correct nav.
def BuildSeries(spec):
    Reset()
    s=CS.ConSeriesFrame("", "S", ["S"], show=False)
    s.Datasource.Rows=[Con(Name=n, URL="index.html" if linked else "") for n, linked in spec]
    assert s.UploadConSeries()
    for i, (n, linked) in enumerate(spec):
        if linked:
            prev, nxt=s.GetPrevNext(i)
            ci=CI.ConInstance("/S", "S", n); ci.ConInstanceRows=[]
            ci.PrevConInstanceName=prev; ci.NextConInstanceName=nxt
            assert ci.Upload(n)
    return s

def Nav(con):
    return FakeFTP.files.get(f"/S/{con}/index.html", "")

def Points(con, target):
    return f"conpubs/S/{target}/index.html" in Nav(con)
