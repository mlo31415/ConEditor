# CE-27: neighbours' prev/next are regenerated when (and only when) a page is actually created for a con.
from cefake import *

# --- double-click on an unlinked row (EditConInstancePage, Create=True) ---
s=BuildSeries([("A", True), ("Mid", False), ("B", True)])
dlgCtl["uploaded"]=False
s.EditConInstancePage(1, Create=True)
Check("not uploaded: A's next still B", Points("A", "B") and not Points("A", "Mid"))
Check("not uploaded: B's prev still A", Points("B", "A") and not Points("B", "Mid"))

s=BuildSeries([("A", True), ("Mid", False), ("B", True)])
dlgCtl["uploaded"]=True
s.EditConInstancePage(1, Create=True)
Check("uploaded: row is linked", s.Datasource.Rows[1].URL == "index.html")
Check("uploaded: A's next now Mid", Points("A", "Mid"))
Check("uploaded: B's prev now Mid", Points("B", "Mid"))

# --- editing an already-linked con does not regenerate the neighbours ---
s=BuildSeries([("A", True), ("Mid", True), ("B", True)])
before=(Nav("A"), Nav("B"))
calls=[]
orig=s.RegenerateAdjacentConInstancePages
s.RegenerateAdjacentConInstancePages=lambda *a, **k: (calls.append(a), orig(*a, **k))
dlgCtl["uploaded"]=True
s.EditConInstancePage(1)
Check("editing a linked con does not regenerate neighbours", calls == [])

# --- RMB Create New Con, new name (not on Fancy) ---
CS.FetchConSeriesFromFancy=lambda *a, **k: (None, None)
def RunCreateNew(uploaded):
    s=BuildSeries([("A", True), ("B", True)])
    CS.MessageBoxInput=lambda *a, **k: "New"
    CS.wx.MessageBox=lambda *a, **k: wx.YES          # "create it anyway?"
    dlgCtl["uploaded"]=uploaded
    s._grid.clickedRow=1
    s.OnPopupCreateNewConPage(None)
    CS.wx.MessageBox=FakeMessageBox
    return s
s=RunCreateNew(False)
Check("create-new not uploaded: A's next still B (no dead link to New)", Points("A", "B") and not Points("A", "New"))
Check("create-new not uploaded: B's prev still A", Points("B", "A") and not Points("B", "New"))
s=RunCreateNew(True)
Check("create-new uploaded: A's next is New", Points("A", "New"))
Check("create-new uploaded: B's prev is New", Points("B", "New"))

# --- RMB Create New Con, found on Fancy ---
def RunCreateFancy(uploaded):
    s=BuildSeries([("A", True), ("B", True)])
    CS.MessageBoxInput=lambda *a, **k: "Fan"
    CS.FetchConSeriesFromFancy=lambda *a, **k: ("S", [Con(Name="Fan")])
    dlgCtl["uploaded"]=uploaded
    s._grid.clickedRow=1
    s.OnPopupCreateNewConPage(None)
    CS.FetchConSeriesFromFancy=lambda *a, **k: (None, None)
    return s
s=RunCreateFancy(False)
Check("fancy not uploaded: A's next still B", Points("A", "B") and not Points("A", "Fan"))
s=RunCreateFancy(True)
Check("fancy uploaded: A's next is Fan, B's prev is Fan", Points("A", "Fan") and Points("B", "Fan"))

# --- RMB Create New Con on an already-listed, page-less name -> "Create 'X'" button ---
class FakeMsgDlg:
    def __init__(self, *a, **k): pass
    def SetYesNoCancelLabels(self, *a): pass
    def SetOKCancelLabels(self, *a): pass
    def ShowModal(self): return wx.ID_YES
    def Destroy(self): pass
CS.wx.MessageDialog=FakeMsgDlg
s=BuildSeries([("A", True), ("Mid", False), ("B", True)])
CS.MessageBoxInput=lambda *a, **k: "Mid"
dlgCtl["uploaded"]=True
s._grid.clickedRow=0
s.OnPopupCreateNewConPage(None)
Check("Create 'Mid' button: A's next is Mid, B's prev is Mid", Points("A", "Mid") and Points("B", "Mid"))

Done()
