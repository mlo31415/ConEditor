# Con instance page drag-and-drop: files dropped on a row are inserted just below it; dropped anywhere else
# they are appended at the bottom; either way in the order dropped. Unsupported items are skipped. In-memory fake server; no network, no real window.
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
    def PutFile(self, pathname, toname, progress=None):
        with open(pathname, "rb") as f:
            FakeFTP.files[self._Abs(toname)]=f.read()
        return True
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

# ================= 5: a drop ON a row inserts just below that row =================
# Frame client coordinates of the middle of grid row `row` (the drop target is on the frame).
d.SetSize(900, 700); d.Layout()
def FramePointOfRow(row):
    d.RefreshWindow()
    rect=d.gRowGrid.CellToRect(row, 0)
    sx, sy=d.gRowGrid.CalcScrolledPosition(rect.x+rect.width//2, rect.y+rect.height//2)
    gw=d.gRowGrid.GetGridWindow()
    p=d.ScreenToClient(gw.ClientToScreen(wx.Point(sx, sy)))
    return p.x, p.y
names=[r.SourcePathname or r.SiteFilename for r in d.Datasource.Rows]   # One, Two, Beta, Photo, Gamma, Delta
pdfE=MakePdf("Epsilon.pdf", 1); pdfF=MakePdf("Zeta.pdf", 1)
x, y=FramePointOfRow(0)
ok=d._OnFilesDropped([pdfE, pdfF], x, y)
rows=d.Datasource.Rows
Check("drop on row 0 reports success", ok is True and len(rows) == 8)
Check("dropped files land just below row 0, in drop order", rows[0] is r0 and [r.SourcePathname for r in rows[1:3]] == [pdfE, pdfF])
Check("the rows that were below are pushed down, in order", [r.SourcePathname or r.SiteFilename for r in rows[3:]] == names[1:])

pdfG=MakePdf("Eta.pdf", 1)
x, y=FramePointOfRow(len(d.Datasource.Rows)-1)
d._OnFilesDropped([pdfG], x, y)
Check("a drop on the last row lands at the bottom", d.Datasource.Rows[-1].SourcePathname == pdfG)

pdfH=MakePdf("Theta.pdf", 1)
x, y=FramePointOfRow(3)
d._OnFilesDropped([pdfH], x, y)
Check("a drop on a middle row lands just below it", d.Datasource.Rows[4].SourcePathname == pdfH)

pdfI=MakePdf("Iota.pdf", 1)
gw=d.gRowGrid.GetGridWindow()
below=d.ScreenToClient(gw.ClientToScreen(wx.Point(10, gw.GetClientSize().height-2)))
n=len(d.Datasource.Rows)
d._OnFilesDropped([pdfI], below.x, below.y)
Check("a drop below the last row (empty grid area) lands at the bottom", d.Datasource.Rows[-1].SourcePathname == pdfI and len(d.Datasource.Rows) == n+1)

pdfJ=MakePdf("Kappa.pdf", 1)
d._OnFilesDropped([pdfJ], 1, 1)      # top-left corner of the frame: not over the grid
Check("a drop off the grid lands at the bottom", d.Datasource.Rows[-1].SourcePathname == pdfJ)

# ================= 6: while dragging files, the row they would land below is tinted =================
dt=d.GetDropTarget()
last=len(d.Datasource.Rows)-1
def Tinted(row): return d.gRowGrid.GetCellBackgroundColour(row, 0) == CF._DRAG_HIGHLIGHT_COLOR
x, y=FramePointOfRow(2)
Check("drag-over returns the suggested result", dt.OnDragOver(x, y, wx.DragCopy) == wx.DragCopy)
Check("hovering row 2 tints row 2 (files land below it)", d._dragHighlightRow == 2 and Tinted(2))
x, y=FramePointOfRow(5)
dt.OnDragOver(x, y, wx.DragCopy)
Check("moving to row 5 moves the tint", d._dragHighlightRow == 5 and Tinted(5) and not Tinted(2))
dt.OnDragOver(1, 1, wx.DragCopy)
Check("hovering off the grid tints the last row (files would be appended)", d._dragHighlightRow == last and Tinted(last))
dt.OnLeave()
Check("leaving the window clears the tint", d._dragHighlightRow is None and not Tinted(last))
x, y=FramePointOfRow(1)
dt.OnDragOver(x, y, wx.DragCopy)
pdfK=MakePdf("Lambda.pdf", 1)
dt.OnDropFiles(x, y, [pdfK])
Check("dropping clears the tint and inserts below the tinted row",
      d._dragHighlightRow is None and not any(Tinted(r) for r in range(len(d.Datasource.Rows))) and d.Datasource.Rows[2].SourcePathname == pdfK)

# ================= 7: Excel files can be dropped, uploaded unchanged, and listed =================
xlsx=MakeFile("Members List.xlsx"); xls=MakeFile("Budget.xls")
n=len(d.Datasource.Rows)
boxes.clear()
ok=d._OnFilesDropped([xlsx, xls])
rows=d.Datasource.Rows
Check("Excel files (.xlsx, .xls) are accepted by drag-and-drop", ok is True and len(rows) == n+2 and not boxes)
xr=rows[-2]
Check("an Excel row has no page count and is not marked for a PDF header", xr.Pages == 0 and xr.HeaderVersion == 0)
FakeFTP.cwd="/SeriesA/Alpha"
d._UploadPdfWithHeaderAndMetadata(xlsx, xr.SiteFilename, {})
Check("an Excel file is uploaded byte-for-byte (no PDF processing)", FakeFTP.files.get("/SeriesA/Alpha/Members List.xlsx") == b"x"*100)
ci=CI.ConInstance("/SeriesA", "SeriesA", "Alpha"); ci.ConInstanceRows=[xr]
assert ci.Upload("Alpha")
page=FakeFTP.files["/SeriesA/Alpha/index.html"]
Check("the page links the Excel file without #view=Fit", 'href="Members%20List.xlsx"' in page)
Check("the link text drops the .xlsx extension", ">Members List</a>" in page)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
