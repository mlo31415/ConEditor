# WxDataGrid's ClippedTextEditor (shared code, tested here): editing a cell wider than the visible grid (e.g. a
# text row merged across every column) keeps the editor inside the visible area, opens with the caret and view
# at the START of the text, and scrolls the text as the caret moves. A typed first key still replaces the value.
# A hidden frame; no window is shown.
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx, wx.grid
app=wx.App()
import WxDataGrid as WDG

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

f=wx.Frame(None, size=(600, 300))
g=wx.grid.Grid(f)
g.CreateGrid(3, 3)
for c in range(3):
    g.SetColSize(c, 400)
dg=WDG.DataGrid(g)
LONG="START "+" ".join(f"word{i}" for i in range(200))+" END"
g.SetCellValue(0, 0, LONG)
g.SetCellSize(0, 0, 1, 3)        # a text row: one cell across all columns, much wider than the window
g.SetCellValue(1, 0, "short")    # a narrow cell entirely inside the visible grid
f.Layout()
visible=g.GetGridWindow().GetClientSize().width

def Begin(row, col):
    g.SetGridCursor(row, col)
    g.EnableCellEditControl()
    ed=g.GetCellEditor(row, col)
    return ed, ed.GetControl()

def TypeFirstKey(ed, key):
    ev=wx.KeyEvent(wx.wxEVT_CHAR); ev.SetUnicodeKey(key); ev.SetKeyCode(key)
    ed.StartingKey(ev)

# ---- 1: the grid's editor is the clipped one ----
ed, ctl=Begin(0, 0)
Check("cells are edited with ClippedTextEditor", isinstance(ed, WDG.ClippedTextEditor))

# ---- 2: a wide cell's editor is clipped to the visible grid ----
r=ctl.GetRect()
Check("the editor is no wider than the visible grid (cell is wider)", g.CellToRect(0, 0).width > visible and r.x >= 0 and r.x+r.width <= visible)

# ---- 3: it opens at the start of the text, unselected ----
Check("the caret starts at the beginning, nothing selected", ctl.GetInsertionPoint() == 0 and ctl.GetSelection() == (0, 0))
Check("the start of the text is in view", ctl.PositionToCoords(0).x >= 0)

# ---- 4: moving the caret right scrolls the text left; Home brings it back ----
ctl.SetInsertionPoint(len(LONG)//2)
Check("moving the caret right scrolls the text left (char 0 off to the left)", ctl.PositionToCoords(0).x < 0)
ctl.SetInsertionPoint(0)
Check("Home scrolls back to the start", ctl.PositionToCoords(0).x >= 0)

# ---- 5: an edit commits to the cell ----
ctl.SetValue(LONG+" MORE")
g.DisableCellEditControl()
Check("an edit is committed to the cell", g.GetCellValue(0, 0) == LONG+" MORE")

# ---- 6: opening by typing a character replaces the value; Backspace/Delete trim ----
ed, ctl=Begin(1, 0)
TypeFirstKey(ed, ord("X"))
Check("a typed first character replaces the value", ctl.GetValue() == "X" and ctl.GetInsertionPoint() == 1)
g.DisableCellEditControl()
Check("...and is committed", g.GetCellValue(1, 0) == "X")
g.SetCellValue(1, 0, "short")
ed, ctl=Begin(1, 0)
TypeFirstKey(ed, wx.WXK_BACK)
Check("Backspace as the first key removes the last character", ctl.GetValue() == "shor")
g.DisableCellEditControl()
ed, ctl=Begin(1, 0)
TypeFirstKey(ed, wx.WXK_DELETE)
Check("Delete as the first key removes the first character", ctl.GetValue() == "hor")
g.DisableCellEditControl()

# ---- 7: a narrow cell's editor keeps the cell's own size ----
ed, ctl=Begin(1, 0)
cr=g.CellToRect(1, 0); sx, _=g.CalcScrolledPosition(cr.x, cr.y)
Check("a cell that fits keeps its full width", abs(ctl.GetRect().width-cr.width) <= 4 and abs(ctl.GetRect().x-sx) <= 4)
g.DisableCellEditControl()

# ---- 8: a wide cell scrolled partly off the left is scrolled back so its start shows ----
g.Scroll(30, -1)
Check("(setup) the text row's start is scrolled off to the left", g.CalcScrolledPosition(0, 0)[0] < 0)
dg._ScrollCellStartIntoView(0, 0)
Check("_ScrollCellStartIntoView brings the cell's start back into view", g.CalcScrolledPosition(0, 0)[0] == 0)

f.Destroy()
print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
sys.stdout.flush()
os._exit(0 if all(results) else 1)     # skip wx's atexit cleanup, which asserts on a never-shown grid's editor
