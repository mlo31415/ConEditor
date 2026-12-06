# View PDF: a row whose PDF has not been uploaded yet (pending add or replace) must open what the Upload will
# send -- a temp copy of the local file with the metadata and page header applied, the local file untouched.
# An uploaded row is downloaded from the server first. In-memory fake server; no network.
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

class FakeFTP:
    files: dict={}; cwd: str="/"; gets: list=[]
    def SetDirectory(self, d, Create=False): return True
    def FileExists(self, p): return False
    def PathExists(self, p): return False
    def GetFileAsString(self, directory, fname, TestLoad=False): return None
    def GetFile(self, serverdir, fname, localpath):
        FakeFTP.gets.append(f"{serverdir}/{fname}")
        with open(localpath, "wb") as f:
            f.write(b"%PDF-server")
        return True
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""

import wx
app=wx.App()
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF
for mod in (CI, CT, CF):
    mod.FTP=FakeFTP
class FakePM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=FakePM

boxes=[]
wx.MessageBox=lambda *a, **k: (boxes.append(a[0] if a else ""), wx.OK)[1]
opened=[]
CF.os.startfile=lambda p: opened.append(p)      # never launch a real PDF viewer

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

import pymupdf as fitz
tmpdir=tempfile.mkdtemp()
def LocalPDF(name):
    p=os.path.join(tmpdir, name)
    doc=fitz.open(); doc.new_page().insert_text((72, 300), "Body text"); doc.save(p); doc.close()
    return p
def ReadBytes(p):
    with open(p, "rb") as f:
        return f.read()
def Title(p):
    with fitz.open(p) as doc:
        return doc.metadata.get("title", "")
def PageText(p):
    with fitz.open(p) as doc:
        return doc[0].get_text()

def Row(site, local=""):
    r=CI.ConInstanceRow(); r.DisplayTitle=site; r.SiteFilename=site; r.SourceFilename=os.path.basename(local); r.SourcePathname=local
    return r

def View(d, row):
    opened.clear(); FakeFTP.gets.clear()
    d._grid.clickedRow=d.Datasource.Rows.index(row)
    d.OnPopupViewPDF(None)

d=CF.ConInstanceDialogClass("/SeriesA", "SeriesA", "Con 1", "", "", Create=True)

added=Row("new.pdf", LocalPDF("new source.pdf"))
replaced=Row("old.pdf", LocalPDF("replacement.pdf"))
uploaded=Row("up.pdf")
d.Datasource.Rows=[added, replaced, uploaded]
d.conInstanceDeltaTracker.Add(added)
d.conInstanceDeltaTracker.Replace(replaced, "old.pdf")

addedBytes=ReadBytes(added.SourcePathname)
View(d, added)
Check("a pending add opens one file, without downloading anything", len(opened) == 1 and FakeFTP.gets == [])
Check("...a temp copy named after the Site Name, not the source itself",
      opened[0] != added.SourcePathname and os.path.basename(opened[0]) == "new.pdf")
Check("...carrying the metadata the upload would add", Title(opened[0]) == "Con 1: new")
Check("...and the page header the upload would add", PageText(opened[0]) != PageText(added.SourcePathname) and "Body text" in PageText(opened[0]))
Check("...leaving the local source file untouched", ReadBytes(added.SourcePathname) == addedBytes)

View(d, replaced)
Check("a pending replace opens a stamped copy of the NEW local file, without downloading",
      len(opened) == 1 and FakeFTP.gets == [] and Title(opened[0]) == "Con 1: old")

View(d, uploaded)
Check("an uploaded row is downloaded from the server", FakeFTP.gets == ["/SeriesA/Con 1/up.pdf"])
Check("...and the downloaded copy is opened", len(opened) == 1 and opened[0].endswith("up.pdf") and os.path.exists(opened[0]))

Check("no error boxes", boxes == [])

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
