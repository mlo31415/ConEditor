# CE's three RMB menus, built with no window shown on a fake server:
#  - each menu has its designed items, dividers and order (all now defined in ConEditor.fbp);
#  - the items once built in code are the frames' own handlers and choosing them reaches those handlers;
#  - on a con instance page the section headings (+Publications .. +Bidding) are enabled only on a row.
from cefake import *
from GenConEditorFrame import GenConEditorFrame
import ConEditorFrame as CEF

def Labels(menu): return [("---" if i.IsSeparator() else i.GetItemLabelText()) for i in menu.GetMenuItems()]

def Fires(frame, item, handler: str) -> bool:
    hit=[]
    # Rebind to a recorder through the same id the generated code bound, then send the menu event
    setattr(frame, handler, lambda e: hit.append(1))
    frame.Unbind(wx.EVT_MENU, id=item.GetId())
    frame.Bind(wx.EVT_MENU, getattr(frame, handler), id=item.GetId())
    frame.ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
    return hit == [1]

# The main window's menu comes entirely from GenConEditorFrame now: ConEditorFrame adds nothing
g=GenConEditorFrame(None)
main=Labels(g.m_GridPopup)
print("MAIN  ", main)
Check("main: menu as designed", main == ["Copy", "Paste", "---", "Insert New Convention Series", "Delete Convention Series", "Edit Convention Series",
                                         "Rename Convention Series", "---", "Bring everything up to date"])
src=open(CEF.__file__, encoding="utf-8").read()
Check("main: ConEditorFrame no longer builds menu items", "wx.MenuItem(" not in src and "AppendSeparator" not in src)
Check("main: ConEditorFrame has the handler", hasattr(CEF.ConEditorFrame, "OnPopupBringEverythingUpToDate"))
# The generated Bind must resolve to the subclass's handler, not the stub
Check("main: handler is overridden (not the Skip stub)", CEF.ConEditorFrame.OnPopupBringEverythingUpToDate is not GenConEditorFrame.OnPopupBringEverythingUpToDate)
g.Destroy()

s=CS.ConSeriesFrame("", "S", ["S"], show=False)
series=Labels(s.m_GridPopup)
print("SERIES", series)
Check("series: menu as designed", series == ["Copy", "Paste", "---", "Create New Convention Page", "Rename Convention Instance Page", "Delete Convention Page",
                                             "Change Convention Series", "---", "Unlink", "Add Cross-Link...", "Edit Extras...", "---", "Allow Cell Edit",
                                             "Update from Fancy 3", "Bring con instance up to date", "Bring whole series up to date"])
for var, h in [("m_popupUpdateFromFancy", "OnPopupUpdateFromFancy"), ("m_popupBringUpToDate", "OnPopupBringConUpToDate"),
               ("m_popupBringSeriesUpToDate", "OnPopupBringSeriesUpToDate")]:
    Check(f"series: {h} is the frame's own (not the Skip stub)", getattr(CS.ConSeriesFrame, h) is not getattr(CS.GenConSeriesFrame, h))
    Check(f"series: choosing {var} reaches {h}", Fires(s, getattr(s, var), h))

d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
inst=Labels(d.m_GridPopup)
print("INST  ", inst)
Check("instance: menu as designed", inst == ["Copy", "Paste", "Add Files", "Delete Selected Row(s)", "Insert Text Line", "Insert Link Line", "Allow Cell Edit", "---",
                                             "+Publications", "+Miscellaneous", "+Newsletter", "+Photos & Video", "+Convention Reports",
                                             "+WSFS, Hugos, Site Selection", "+Bidding", "---", "Update File", "Replace URL", "Link to PDF Page...", "Regenerate PDF Header",
                                             "Open row target in Browser", "View PDF", "Open Full Page in Browser", "---", "Create Sub-Page", "Move to Sub-Page...",
                                             "Move to different con..."])
for var, h in [("m_popupReplaceURL", "OnPopupReplaceURL"), ("m_popupLinkToPdfPage", "OnPopupLinkToPdfPage"), ("m_popupViewPDF", "OnPopupViewPDF"), ("m_popupMoveToDifferentCon", "OnPopupMoveToDifferentCon")]:
    Check(f"instance: {h} is the frame's own (not the Skip stub)", getattr(CF.ConInstanceDialogClass, h) is not getattr(CF.GenConInstanceFrame, h))
    Check(f"instance: choosing {var} reaches {h}", Fires(d, getattr(d, var), h))

# ---- The section headings are enabled only when the right-click is on a row ----
from ConInstance import ConInstanceRow
HEADINGS=["m_popupPublications", "m_popupMiscellaneous", "m_popupNewsletter", "m_popupPhotosAndVideo", "m_popupConventionReports",
          "m_popupWSFSstuff", "m_popupBidding"]
class FakeClick:
    def __init__(self, row: int, col: int=0):
        self._row=row; self._col=col
        self.Position=wx.Point(0, 0)
        self.EventObject=d.gRowGrid
    def GetRow(self): return self._row
    def GetCol(self): return self._col
    def Skip(self): pass
popups=[]
d.PopupMenu=lambda *a, **k: popups.append(1)       # (never show the menu)
rows=[]
for name in ("a.pdf", "b.pdf"):
    r=ConInstanceRow(); r.SiteFilename=name; r.DisplayTitle=name
    rows.append(r)
d.Datasource.Rows=rows
d.RefreshWindow()

def HeadingsEnabled() -> list[bool]: return [getattr(d, h).IsEnabled() for h in HEADINGS]
for row, col in [(0, 0), (1, 0), (1, 2)]:
    d.OnGridCellRightClick(FakeClick(row, col))
    Check(f"headings: all enabled on a row (row {row}, col {col})", all(HeadingsEnabled()))
for row in (2, 5):
    d.OnGridCellRightClick(FakeClick(row))
    Check(f"headings: all disabled below the last row (row {row})", not any(HeadingsEnabled()))
    Check(f"headings: Add Files is still offered below the last row (row {row})", d.m_popupAddFiles.IsEnabled())
Check("headings: the menu was popped once per click", len(popups) == 5)
Done()
