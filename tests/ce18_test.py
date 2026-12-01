# CE-18: a con whose name contains a colon must upload its index.html AND its files to the SAME folder
# (named for the full con name), with no truncation prompt. Previously index.html went to a truncated
# folder while the files/link/download used the full name. In-memory fake server; no network.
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
    def PutFile(self, localpath, fname):
        FakeFTP.files[self._Abs(fname)]="<<"+os.path.basename(localpath)+">>"; return True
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

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

CON="Swancon 2004: Chronopolis"      # a colon name; the folder before the colon would be "Swancon 2004"
FULL=f"/SeriesA/{CON}"
TRUNC="/SeriesA/Swancon 2004"

# A brand-new colon-named con (nothing on the server yet), opened in Create mode.
FakeFTP.files={}; FakeFTP.cwd="/"
d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", CON, "", "", Create=True)
d.ConInstanceName=CON
# One file row to upload (non-PDF so no PyMuPDF needed).
fr=CI.ConInstanceRow(); fr.DisplayTitle="Doc"; fr.SiteFilename="doc.jpg"; fr.SourceFilename="doc.jpg"
fr.SourcePathname="/local/doc.jpg"; fr.Size=0.1
d.Datasource.Rows=[fr]
d.conInstanceDeltaTracker.Add(fr)

ok=d.DoConInstanceUpload(FakePM(), UploadFiles=True)
Check("the upload succeeded", ok)
Check("index.html went to the FULL-name folder", f"{FULL}/index.html" in FakeFTP.files)
Check("the file went to the SAME full-name folder", f"{FULL}/doc.jpg" in FakeFTP.files)
Check("nothing was written to a truncated 'Swancon 2004' folder", not any(k.startswith(TRUNC+"/") for k in FakeFTP.files))
Check("no colon-truncation prompt was shown", not any("colon" in b.lower() for b in boxes))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
