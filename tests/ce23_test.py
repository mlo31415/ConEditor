# CE-23: FetchConSeriesFromFancy -- timeout on the request, no popup when silent=True, no IndexError on an
# empty <th>, and the retry passes retry=True + silent through. Network stubbed; no real HTTP.
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx
app=wx.App()
import ConEditorHelpers as CEH

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

boxes=[]
wx.MessageBox=lambda *a, **k: boxes.append(a[0] if a else "")

class FakeResp:
    def __init__(self, text): self.text=text

PAGE_EMPTY_TH=(
    '<html><body><table class="wikitable mw-collapsible">'
    '<tr><th>Convention</th><th></th><th>Dates</th><th>Location</th></tr>'   # NOTE the empty <th>
    '<tr><td>Boskone 1</td><td>x</td><td>1941</td><td>Boston</td></tr>'
    '</table></body></html>')

PAGE_BADROW=(
    '<html><body><table class="wikitable mw-collapsible">'
    '<tr><th>Convention</th><th>z</th><th>Dates</th><th>Location</th></tr>'
    '<tr><td>Good Con</td><td>x</td><td>1950</td><td>NYC</td></tr>'
    '<tr><td>Short Row</td><td>x</td><td>1951</td></tr>'                      # 3 cells, headers are 4 -> bad row
    '</table></body></html>')

# ---- 1: timeout is passed to requests.get ----
calls={}
def rec_get(url, **k):
    calls.update(k); return FakeResp(PAGE_EMPTY_TH)
CEH.requests.get=rec_get
name, cons=CEH.FetchConSeriesFromFancy("Boskone")
Check("requests.get is called with a timeout", calls.get("timeout") == 30)

# ---- 2: an empty <th> no longer raises IndexError; the table still parses ----
Check("empty <th> parses without IndexError and returns the con", cons is not None and any(c.Name == "Boskone 1" for c in cons))

# ---- 3: malformed-row popup is suppressed when silent=True, shown when silent=False ----
CEH.requests.get=lambda url, **k: FakeResp(PAGE_BADROW)
boxes.clear()
CEH.FetchConSeriesFromFancy("Boskone", silent=True)
Check("silent=True: no malformed-rows popup", not any("wrong number" in b for b in boxes))
boxes.clear()
CEH.FetchConSeriesFromFancy("Boskone", silent=False)
Check("silent=False: the malformed-rows popup is shown", any("wrong number" in b for b in boxes))

# ---- 4: on a network error the retry passes retry=True (so a second failure does NOT prompt again) ----
prompts={"n": 0}
class FakeDlg:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ShowModal(self): prompts["n"]+=1; return wx.ID_OK
    def GetValue(self): return "Another Name"
wx.TextEntryDialog=FakeDlg
def always_fail(url, **k): raise ConnectionError("boom")
CEH.requests.get=always_fail
r=CEH.FetchConSeriesFromFancy("Boskone", silent=False)
Check("a failing fetch prompts exactly once (retry=True stops a second prompt loop)", prompts["n"] == 1)
Check("...and ultimately returns (None, None)", r == (None, None))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
