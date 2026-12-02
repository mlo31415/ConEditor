# Con instance page drag-and-drop: files dropped anywhere on the window are appended as new rows at the
# bottom, in the order dropped; unsupported items are skipped. In-memory fake server; no network, no real window.
import os, sys, re, tempfile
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
import pymupdf as fitz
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
CF.ConInstanceDialogClass.ShowModal=lambda self, *a, **k: wx.ID_CANCEL

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# Source files to drop: two PDFs, an image and an unsupported text file.
src=tempfile.mkdtemp()
def MakePdf(name, pages):
    p=os.path.join(src, name)
    doc=fitz.open()
    for _ in range(pages):
        doc.new_page()
    doc.save(p); doc.close()
    return p
def MakeFile(name):
    p=os.path.join(src, name)
    with open(p, "wb") as f:
        f.write(b"x"*100)
    return p
pdfB=MakePdf("Beta.pdf", 3)
pdfC=MakePdf("Gamma.pdf", 1)
img=MakeFile("Photo.jpg")
txt=MakeFile("notes.txt")

FakeFTP.files={}; FakeFTP.cwd="/"
top=CI.ConInstance("/SeriesA", "SeriesA", "Alpha"); top.ConInstanceRows=[]
assert top.Upload("Alpha"), "could not build Alpha"
d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Alpha", "", "", Create=False)

# ================= 1: the whole window is the drop target =================
Check("the frame has a file drop target", isinstance(d.GetDropTarget(), wx.FileDropTarget))
Check("the grid window has no drop target of its own (drops fall through to the frame)", d.gRowGrid.GetGridWindow().GetDropTarget() is None)

# ================= 2: dropped files are appended at the bottom, in order =================
r0=CI.ConInstanceRow(); r0.DisplayTitle="Existing one"; r0.SiteFilename="One.pdf"
r1=CI.ConInstanceRow(); r1.DisplayTitle="Existing two"; r1.SiteFilename="Two.pdf"
d.Datasource.Rows=[r0, r1]
boxes.clear()
ok=d._OnFilesDropped([pdfB, txt, img, pdfC])
rows=d.Datasource.Rows
Check("drop reports success", ok is True)
Check("existing rows stay on top, in place", rows[0] is r0 and rows[1] is r1)
Check("three supported files appended", len(rows) == 5)
Check("appended in drop order", [r.SourcePathname for r in rows[2:]] == [pdfB, img, pdfC])
Check("PDF page count read", rows[2].Pages == 3 and rows[4].Pages == 1)
Check("new rows get a display title", rows[2].DisplayTitle == "Beta.pdf")
Check("the skipped text file is reported", any("notes.txt" in b for b in boxes))

# ================= 3: a second drop appends below the first =================
pdfD=MakePdf("Delta.pdf", 2)
d._OnFilesDropped([pdfD])
Check("a later drop lands at the very bottom", d.Datasource.Rows[-1].SourcePathname == pdfD and len(d.Datasource.Rows) == 6)

# ================= 4: nothing usable -> nothing added =================
boxes.clear()
ok=d._OnFilesDropped([txt])
Check("an all-unsupported drop adds nothing", ok is False and len(d.Datasource.Rows) == 6)
Check("and says so", any("None of the dropped items" in b for b in boxes))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
