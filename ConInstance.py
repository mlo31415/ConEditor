from __future__ import annotations

import os
import re
import html
from urllib.parse import quote, unquote

from datetime import datetime

from HelpersPackage import Int0, Float0, RemoveAccents, PyiResourcePath, MessageBox, RemoveHTMLishWhitespace, RemoveAllHTMLTags
from HelpersPackage import FindBracketedText2, FindNextBracketedText, FindLinkInString, FormatLink, SubstituteHTML, WikiPagenameToWikiUrlname
from WxDataGrid import GridDataSource, Color, GridDataRowClass, ColDefinition, ColDefinitionsList, IsEditable
from FTP import FTP
from Log import Log, LogError

# Marker drawn in front of a (created) sub-page link so it reads as a folder. Purely decorative and
# regenerated on every upload -- it is never parsed back, so it does not affect the html round-trip.
# Phase-1 placeholder glyph; a Windows-Explorer-style icon image can replace it later.
_SUBPAGE_ICON="\U0001F4C1&nbsp;"   # 📁


# A con series whose name starts with xxx, yyy or zzz is a test series. It stays on the live site (so it can
# be used for testing and debugging) but is hidden in the main con list and its pages are marked noindex.
def IsTestSeries(name: str) -> bool:
    return name.strip().lower().startswith(("xxx", "yyy", "zzz"))

# Mark a page as not to be indexed by search engines
def AddNoindex(file: str) -> str:
    return file.replace("</head>", '<meta name="robots" content="noindex, nofollow">\n</head>', 1)


# Some old CE versions left an HTML entity (e.g. an apostrophe as &#x27;) inside a stored link, and each
# download->upload cycle escaped it again (&amp;#x27;, &amp;amp;#x27;, ...), eventually breaking the link.
# Fully decode by unescaping repeatedly until the string stops changing, so a once- or many-times-escaped
# value collapses back to clean text (and re-uploading the page then emits a single, correct encoding).
def _UnescapeUntilStable(s: str) -> str:
    while True:
        u=html.unescape(s)
        if u == s:
            return s
        s=u


# Encode the URL-significant characters '?' and '#' in a raw server path segment (%3F / %23) before it becomes
# an href. In an <a href> a raw '?' starts the query string and a raw '#' starts the fragment, so a browser
# requesting e.g. ".../Should We Bid?/index.html" asks for ".../Should We Bid" and 404s. (CE reaches the same
# path over FTP, where both are ordinary characters, which is why it opens fine there.) Apply this to the raw
# name only -- never after html-escaping, which turns "'" into "&#x27;" whose '#' must not be touched.
# unquote() on download turns %3F/%23 back into '?'/'#', so it round-trips.
def _EncodePathChars(s: str) -> str:
    return s.replace("?", "%3F").replace("#", "%23")


# An individual file to be listed under a convention
# This is a single row
class ConInstanceRow(GridDataRowClass):

    def __init__(self) -> None:
        self._displayTitle: str=""      # The name as shown to the world on the website
        self._notes: str=""             # The free-format description
        self._localfilename: str=""     # The filename of the source file
        self._localpathname: str="."    # The local pathname of the source file (path+filename)
        self._sitefilename: str=""      # The name to be used for this file on the website (It will be (part of) the URL and holds the URL for link rows.)
        self._size: int=0               # The file's size in bytes
        self._isText: bool=False        # Is this a piece of text rather than a convention?
        self._isLink: bool=False        # Is this a link?
        self._isSubPage: bool=False     # Is this a link to a sub-page (an SP owned by this page)?
        self._pages: int=0              # Page count
        self._headerVersion: int=0      # For a PDF file row: the PDF_HEADER_VERSION its stamped header was last brought to (0 = unknown). Stored on the page as a hidden "<!--hv=N-->" so it round-trips and is not re-done needlessly.
        # For a sub-page row: the roll-up marker for the whole sub-page -- the (CIP format, PDF header) versions
        # that sub-page (and anything nested under it) was last fully verified at. Stored on this page as a hidden
        # "<!--d=cip.pdf-->" in the sub-page's <li>, exactly as a con row carries one on its con-series page, so a
        # con that owns sub-pages can be certified complete without re-opening them. 0 = never verified.
        self._doneCipVersion: int=0
        self._donePdfVersion: int=0


    def __str__(self) -> str:
        s=""
        if len(self.SourceFilename) > 0:
            s+="Source="+self.SourceFilename+"; "
        if len(self.SiteFilename) > 0:
            s+="Sitename="+self.SiteFilename+"; "
        if len(self.DisplayTitle) > 0:
            s+="Display="+self.DisplayTitle+"; "
        if len(self.Notes) > 0:
            s+="Notes="+self.Notes+"; "
        if Float0(self.Size) > 0:
            s+="Size="+str(self.Size)+"; "
        if Int0(self.Pages) > 0:
            s+="Pages="+str(self.Pages)+"; "
        if self.IsTextRow:
            s+="IsTextRow; "
        if self.IsLinkRow:
            s+="IsLinkRow; "
        if self.IsSubPageRow:
            s+="IsSubPageRow; "

        return s

    # Make a deep copy of a ConInstanceRow
    def Copy(self) -> ConInstanceRow:
        cf=ConInstanceRow()
        cf._displayTitle=self._displayTitle
        cf._notes=self._notes
        cf._localfilename=self._localfilename
        cf._localpathname=self._localpathname
        cf._sitefilename=self._sitefilename
        cf._size=self._size
        cf._isText=self._isText
        cf._isLink=self._isLink
        cf._isSubPage=self._isSubPage
        cf._pages=self._pages
        cf._headerVersion=self._headerVersion
        cf._doneCipVersion=self._doneCipVersion
        cf._donePdfVersion=self._donePdfVersion
        return cf

    def __hash__(self) -> int:
        tot=hash(self._displayTitle.strip()+self._notes.strip()+self._localfilename.strip()+self._localpathname.strip()+self._sitefilename.strip())
        # A sub-page row's roll-up marker is included so that certifying a sub-page (which raises the marker)
        # marks this page as needing saving, and the normal save-on-close persists the new marker to the server.
        return tot+hash(self._size)+hash(self._isText)+hash(self._isSubPage)+Int0(self.Pages)+hash(self._doneCipVersion)+hash(self._donePdfVersion)

    def Signature(self) -> int:
        return self.__hash__()


    def append(self, val) -> None:
        LogError("Call to ConInstanceRow().append which should never happen.")
        assert False
    def DelCol(self, icol) -> None:
        LogError("Call to ConInstanceRow().DelCol which should never happen.")
        assert False

    @property
    def DisplayTitle(self) -> str:      
        return self._displayTitle
    @DisplayTitle.setter
    def DisplayTitle(self, val: str) -> None:      
        self._displayTitle=val

    @property
    def Notes(self) -> str:      
        return self._notes
    @Notes.setter
    def Notes(self, val: str) -> None:      
        self._notes=val

    @property
    def SourcePathname(self) -> str:      
        return self._localpathname
    @SourcePathname.setter
    def SourcePathname(self, val: str) -> None:      
        self._localpathname=val
        self._localfilename=os.path.basename(val)


    @property
    def SourceFilename(self) -> str:      
        return self._localfilename
    @SourceFilename.setter
    def SourceFilename(self, val: str) -> None:      
        self._localfilename=val
        self._localpathname="invalidated"

    # When a line is a text line, it stores the text in DisplayTitle.  This is just an alias to make the code a bit more comprehensible.
    @property
    def TextLineText(self) -> str:
        return self.DisplayTitle
    @TextLineText.setter
    def TextLineText(self, val: str) -> None:
        self.DisplayTitle=val


    @property
    def SiteFilename(self) -> str:      
        return self._sitefilename
    @SiteFilename.setter
    def SiteFilename(self, val: str) -> None:      
        # Strip: the FTP server drops a leading space from a STOR/RNTO name, so a name kept with one
        # produces a link (%20Name.pdf) to a file that does not exist. Stripping here also repairs such a
        # name when an old page is downloaded, so the next upload writes the corrected link.
        self._sitefilename=RemoveAccents(val).strip()


    # Size is in MB
    @property
    def Size(self) -> float:
        return self._size
    @Size.setter
    def Size(self, val: int|float|str) -> None:
        if isinstance(val, str):
            val=Float0(val)
        if val > 500:  # We're looking for a value in MB, but if we get a value in bytes, convert it
            val=val/(1024**2)
        self._size=val

    @property
    def Pages(self) -> int:      
        if self._pages is None:
            return 0
        return self._pages
    @Pages.setter
    def Pages(self, val: int|str) -> None:      
        if type(val) is str:
            val=Int0(val)
        self._pages=val

    # For a PDF file row, the PDF_HEADER_VERSION its stamped header was last brought to (0 = unknown/none).
    @property
    def HeaderVersion(self) -> int:
        return self._headerVersion
    @HeaderVersion.setter
    def HeaderVersion(self, val: int) -> None:
        self._headerVersion=Int0(val)

    # For a sub-page row: the (CIP format, PDF header) versions the whole sub-page was last fully verified at.
    @property
    def DoneCipVersion(self) -> int:
        return self._doneCipVersion
    @DoneCipVersion.setter
    def DoneCipVersion(self, val: int) -> None:
        self._doneCipVersion=Int0(val)

    @property
    def DonePdfVersion(self) -> int:
        return self._donePdfVersion
    @DonePdfVersion.setter
    def DonePdfVersion(self, val: int) -> None:
        self._donePdfVersion=Int0(val)

    @property
    def IsTextRow(self) -> bool:
        return self._isText
    @IsTextRow.setter
    def IsTextRow(self, val: bool) -> None:
        self._isText=val

    @property
    def IsLinkRow(self) -> bool:
        return self._isLink
    @IsLinkRow.setter
    def IsLinkRow(self, val: bool) -> None:
        self._isLink=val

    # A sub-page (SP) link: this row points at an SP owned by this page, stored as a sub-folder
    # "{SiteFilename}/index.html". SiteFilename empty => the SP has not been created yet (renders as
    # plain, unlinked text, like an unlinked con row on a ConSeries page).
    @property
    def IsSubPageRow(self) -> bool:
        return self._isSubPage
    @IsSubPageRow.setter
    def IsSubPageRow(self, val: bool) -> None:
        self._isSubPage=val


    # Get or set a value by name or column number in the grid
    def __getitem__(self, index: int|slice) -> str|int|float:
        # (Could use return eval("self."+name))
        if index == 0:
            return self.DisplayTitle
        if index == 1:
            return self.SourceFilename
        if index == 2:
            return self.SiteFilename
        if index == 3:
            if self.Pages == 0:
                return ""
            return self.Pages
        if index == 4:
            return f"{self.Size:.1f}"
        if index == 5:
            return self.Notes
        LogError(f"GetVal can't interpret '{index}'")
        raise KeyError(f"GetVal can't interpret '{index}'")

    def __setitem__(self, index: int|slice, value: str) -> None:      
        # (Could use return eval("self."+name))
        if index == 0:
            self.DisplayTitle=value
            return
        if index == 1:
            self.SourceFilename=value
            return
        if index == 2:
            self.SiteFilename=value
            return
        if index == 3:
            if isinstance(value, int):
                self.Pages=value
            else:
                self.Pages=Int0(value.strip())
            return
        if index == 4:
            self.Size=Float0(value)
            return
        if index == 5:
            self.Notes=value
            return
        LogError(f"SetVal can't interpret '{index}'")
        raise KeyError(f"SetVal can't interpret '{index}'")


    @property
    def IsEmptyRow(self) -> bool:      
        return self.SourceFilename == "" and self.SiteFilename == "" and self.DisplayTitle == "" and Int0(self.Pages) == 0 and self.Notes == ""



#####################################################################################################
#####################################################################################################
# A class to hold a con instance for uploading and downloading
class ConInstance:

    def __init__(self, basedir: str, seriesname: str, conname: str):
        self._seriesname: str=seriesname
        self._conname: str=conname

        self.FTPSeriesRootPath: str=basedir

        # Sub-page (SP) support. A CIP leaves these at their defaults; an SP sets IsSubPage and carries the
        # identity of the owning con instance (the "root CIP") so its title/buttons can point back to it.
        self.IsSubPage: bool=False
        self.RootSeriesName: str=seriesname     # owning con's series (== seriesname for a con instance)
        self.RootConName: str=conname           # owning con instance (== conname for a con instance)

        self.PrevConInstanceName: str=""
        self.NextConInstanceName: str=""

        self.Credits: str=""
        self.Toptext: str=""
        self.ConInstanceRows: list[ConInstanceRow]=[]


 # ----------------------------------------------
    def Download(self) -> bool:

        def ValidLocalLink(link: str) -> bool:    # Made a method because it might be reused
            if link is None or link == "":
                return False
            if link[0] == ".":
                return False
            if "/" in link:
                return False
            return True

        if not ValidLocalLink(self._conname):
            return False

        file=FTP().GetFileAsString(f"{self.FTPSeriesRootPath}/{self._conname}", "index.html")
        if file is None:
            LogError(f"DownloadConInstancePage: '{self.FTPSeriesRootPath}/{self._conname}/index.html' does not exist -- create a new file and upload it")
            # wx.MessageBox(self.FTPSeriesRootPath+"/"+self._coninstancename+"/index.html does not exist -- create a new file and upload it")
            return False  # Just return with the ConInstance page empty

        # (There used to be a guard here that raised on any "/n" in the file. It was bogus: "/n" occurs
        # legitimately inside URLs and filenames -- e.g. a link to ".../NASFiC/n02-p00.html" -- so it aborted
        # the load of perfectly good pages. Removed.)

        # Without a complete <body> and <fanac-table> this is not a readable con page (e.g. a truncated
        # download). It must not be loaded as an empty page: an upload would then replace the real page's
        # list of files with nothing. (FindBracketedText2 can't be used to test for this -- it returns "" both
        # for a missing tag and for an empty one. The other tags are optional: some older pages lack them.)
        for tag in ("body", "fanac-table"):
            if re.search(f"<{tag}[^>]*>.*</{tag}>", file, flags=re.IGNORECASE|re.DOTALL) is None:
                LogError(f"DownloadConInstancePage(): Can't find <{tag}>...</{tag}> in '{self.FTPSeriesRootPath}/{self._conname}/index.html'")
                return False

        body, _=FindBracketedText2(file, "body", caseInsensitive=True)

        fanacstuff, _=FindBracketedText2(body, "fanac-stuff", caseInsensitive=True)
        self.Toptext=fanacstuff

        fanaccredits, _=FindBracketedText2(body, "fanac-credits", caseInsensitive=True)
        m=re.match(r"^\s*Credits?:?\s*(?:Publications provided by )?(.*?)\s*(<br>)?\s*$", fanaccredits)  # Remove some debris that shows up on older pages.
        if m is not None:
            fanaccredits=m.group(1)
        self.Credits=html.unescape(fanaccredits)

        rows: list[tuple[str, str]]=[]
        ulists, _=FindBracketedText2(body, "fanac-table", caseInsensitive=True)

        # The ulists are a series of ulist items, each ulist is a series of <li></li> items
        # The tags usually have ' id="conpagetable"' which can be ignored
        remainder=ulists.replace(' id="conpagetable"', "")
        while True:
            lead, tag, contents, remainder=FindNextBracketedText(remainder)
            if tag == "":
                break
            #Log(f"*** {tag=}  {contents=}")
            if tag == "ul":
                remainder=lead+contents+remainder  # If we encounter a <ul>...</ul> tag, we edit it out, keeping what's outside it and what's inside it
                continue
            rows.append((tag, contents))

        # Get the next and previous conventions from the buttons at the bottom. The button text was written
        # html.escape()d, so unescape it here (fully, to repair any earlier double-escaping) -- otherwise a
        # con name containing '&' or "'" drifts and its re-generated button URL (quote()d on upload) breaks.
        # The "no neighbour" placeholder is written as a plain "first"/"last" (older pages used "(first)"/
        # "(last)"); treat all those forms as empty so they are not mistaken for a real con name.
        # Newer buttons also carry a <span class="navarrow"> arrow beside the name; drop it first.
        pbutton, _=FindBracketedText2(body, "fanac-prevCon")
        if pbutton != "":
            pbutton,_=FindBracketedText2(pbutton, "button")
            pbutton=re.sub(r'<span class="navarrow"[^>]*>.*?</span>', "", pbutton)
            pbutton=_UnescapeUntilStable(pbutton).strip()
            if pbutton not in ("", "first", "(first)"):
                self.PrevConInstanceName=pbutton
        nbutton, _=FindBracketedText2(body, "fanac-nextCon")
        if nbutton != "":
            nbutton,_=FindBracketedText2(nbutton, "button")
            nbutton=re.sub(r'<span class="navarrow"[^>]*>.*?</span>', "", nbutton)
            nbutton=_UnescapeUntilStable(nbutton).strip()
            if nbutton not in ("", "last", "(last)"):
                self.NextConInstanceName=nbutton

        # Now decode the lines
        for row in rows:
            if row[0] == "li":
                #Log(f"\n{row[1]=}")
                conf=ConInstanceRow()
                # A hidden "<!--hv=N-->" marks a file row's stamped-header version. Read it, then drop it from
                # the working text so it doesn't interfere with the link/notes parsing below.
                licontents=row[1]
                mhv=re.search(r"<!--hv=(\d+)-->", licontents)
                if mhv is not None:
                    conf.HeaderVersion=Int0(mhv.group(1))
                    licontents=licontents[:mhv.start()]+licontents[mhv.end():]
                # A hidden "<!--d=cip.pdf-->" marks a sub-page row's roll-up version (how far that whole sub-page
                # was last verified). Read it, then drop it from the working text so it doesn't disturb parsing.
                md=re.search(r"<!--d=(\d+)\.(\d+)-->", licontents)
                if md is not None:
                    conf.DoneCipVersion=Int0(md.group(1))
                    conf.DonePdfVersion=Int0(md.group(2))
                    licontents=licontents[:md.start()]+licontents[md.end():]
                # We're looking for an <a></a> followed by <small>/</small>
                a, rest=FindBracketedText2(licontents, "a", includeBrackets=True)
                #Log(f"{a=}   {rest=}")
                if a == "":
                    # An <li> with no <a> is an uncreated sub-page link: plain, unlinked text (the SP has
                    # not been entered/created yet), exactly like an unlinked con row on a ConSeries page.
                    # Split out a trailing "(notes)" the same way ConSeries splits an unlinked name. Use the
                    # marker-stripped text (an uncreated sub-page carries no marker today, but stay consistent).
                    txt=licontents
                    notes=""
                    mn=re.search(r"\((.*)\)\s*$", txt, flags=re.DOTALL)
                    if mn is not None:
                        notes=mn.group(1)
                        txt=txt[:mn.start()]
                    conf.DisplayTitle=html.unescape(RemoveHTMLishWhitespace(txt).strip())
                    conf.Notes=html.unescape(RemoveHTMLishWhitespace(notes).strip())
                    if conf.DisplayTitle != "":
                        conf.IsSubPageRow=True
                        self.ConInstanceRows.append(conf)
                    continue
                _, href, text, _=FindLinkInString(a)
                if href == "":
                    LogError(f"DownloadConInstancePage(): Can't find href= in <a> tag in {row}")
                    return False
                # A created sub-page link is a relative "{folder}/index.html". FindLinkInString strips the
                # scheme, so an external link comes back starting with "//"; a sub-page link does not.
                # Recognize it before the general foreign-link test below (which also fires on the "/").
                hrefDecoded=unquote(html.unescape(href))
                if hrefDecoded.endswith("/index.html") and not href.strip().startswith("//"):
                    conf.DisplayTitle=html.unescape(text)
                    conf.SiteFilename=hrefDecoded[:-len("/index.html")]
                    conf.IsSubPageRow=True
                    mn=re.search(r"\((.*)\)", rest, flags=re.DOTALL)   # notes (ignoring the leading folder icon)
                    if mn is not None:
                        conf.Notes=html.unescape(RemoveHTMLishWhitespace(mn.group(1)).strip())
                    self.ConInstanceRows.append(conf)
                    continue
                # if href is a foreign link, then this is a link line
                if "/" in href:
                    conf.DisplayTitle=_UnescapeUntilStable(text)
                    # Store the href fully HTML-unescaped so it round-trips: FormatLink re-escapes it (& -> &amp;)
                    # on upload, so storing the raw "&amp;" form made each cycle re-escape it again (&amp;amp;...).
                    # Do NOT percent-decode a foreign URL -- its %-encoding can be significant (unlike a local
                    # filename, which the file-row branch below does unquote).
                    conf.SiteFilename=_UnescapeUntilStable(href)
                    conf.IsLinkRow=True
                    self.ConInstanceRows.append(conf)
                    continue
                # Strip any view-Fit specs from the end of the URL.  There may be more than one.
                # They may be of the form
                #       #view=Fit
                #       #xxx=yyy&view-Fit
                # Strategy is to first remove all view=Fit&, then any #view=Fit
                while "view=fit" in href.lower():
                    href=re.sub("view=fit&", "", href, count=99, flags=re.IGNORECASE)
                    href=re.sub("#view=fit", "", href, count=1, flags=re.IGNORECASE)    # Note that if the view=Fit was followed by &anything, it would have been deleted in the previous line

                # It appears to be an ordinary file like
                conf.DisplayTitle=_UnescapeUntilStable(text)
                # Decode the href back to the plain filename (undo the HTML-escaping and percent-encoding
                # applied by FormatLink on upload) so SiteFilename matches the plain form used by AddFiles.
                # Percent-decode FIRST, then unescape repeatedly: old links mangled the apostrophe in several
                # ways -- "&#x27;", double-escaped "&amp;#x27;", and even "&%23x27;" (the '#' percent-encoded
                # as %23). Decoding %23->'#' before the entity pass lets all of them collapse to clean text.
                conf.SiteFilename=_UnescapeUntilStable(unquote(href))

                if len(rest.strip()) > 0:
                    # The <small>(size; pages)</small> part is optional: Upload leaves it out for a file with neither
                    # a size nor a page count, and the row may still have notes. (With no <small>, small is ""
                    # and notes is everything after the link.)
                    small, notes=FindBracketedText2(rest, "small")
                    small=html.unescape(small).replace("\xa0", " ")  # unescape all entities; &nbsp; becomes \xa0
                    m=re.match(".*?([0-9.]+) MB", small, re.IGNORECASE)
                    if m is not None:
                        conf.Size=Float0(m.group(1))
                    m=re.match(".*?([0-9]+) pp", small, re.IGNORECASE)
                    if m is not None:
                        conf.Pages=Int0(m.group(1))

                    # Get the notes, if any.  Remove surrounding whitespace and parens.
                    notes=html.unescape(RemoveHTMLishWhitespace(notes).strip().removeprefix("(").removesuffix(")"))
                    conf.Notes=notes

                self.ConInstanceRows.append(conf)

            elif row[0] == "b":
                conf=ConInstanceRow()
                conf.IsTextRow=True
                # Upload html.escape()d this text (so '&'->'&amp;', "'"->"&#x27;"). Reverse it here so the
                # text round-trips; unescape-until-stable also repairs rows already double-escaped by an
                # earlier round trip (e.g. "&amp;amp;", "&amp;#x27;").
                conf.TextLineText=_UnescapeUntilStable(row[1])
                self.ConInstanceRows.append(conf)

        return True


    # Upload the current con.
    # Return the name it was uploaded under
    def Upload(self, conname: str) -> bool:

        # Read in the template
        try:
            # Log(f"sys.path[0]=  {sys.path[0]}")
            # Log(f"sys.argv[0]=  {sys.argv[0]}")
            # Log(f"{os.path.join(sys.path[0], 'Template-ConPage.html')=}")
            with open(PyiResourcePath("Template-ConPage.html"), encoding='utf-8') as f:
                file=f.read()
        except Exception:
            MessageBox("Can't read 'Template-ConPage.html'")
            Log("Can't read 'Template-ConPage.html'")
            return False

        # Fix the relative depth of the page's static assets (stylesheet + logos). The template is written
        # for a con instance two levels below /conpubs ("../../"); a sub-page sits deeper, so recompute the
        # number of "../" from the page's own path. For a con instance this reproduces "../../" exactly.
        up="../"*(len([s for s in self.FTPSeriesRootPath.split("/") if s])+1)
        file=file.replace('href="../../conpubs.css"', f'href="{up}conpubs.css"')
        file=file.replace('src="../../logo-rect.png"', f'src="{up}logo-rect.png"')
        file=file.replace('src="../../Logo.gif"', f'src="{up}Logo.gif"')

        # We want to do substitutions, replacing whatever is there now with the new data
        # The con's name is tagged with <fanac-instance>, the random text with "fanac-headertext"
        # The page title. For a con instance it is just the con name; for a sub-page it is the breadcrumb
        # from the owning con down to it (e.g. "xxx 0/Secrets"), dropping the series.
        if self.IsSubPage:
            segs=[s for s in self.FTPSeriesRootPath.split("/") if s]+[conname]
            pagetitle="/".join(segs[1:])
            canonical_url="https://fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"
        else:
            pagetitle=conname
            canonical_url=f"https://fanac.org/conpubs/{quote(self._seriesname, safe='')}/{quote(conname, safe='')}/"
        # The big title links to Fancyclopedia -- for a sub-page, to its owning con's page (RootConName).
        fancylink=FormatLink(f"https://fancyclopedia.org/{WikiPagenameToWikiUrlname(self.RootConName)}", pagetitle)
        file=SubstituteHTML(file, "title", html.escape(pagetitle))
        file=file.replace("fanac-meta-url", canonical_url)
        file=file.replace("fanac-meta-title", f"{html.escape(conname)} publications and documents — fanac.org")
        file=file.replace("fanac-meta-credits", html.escape(self.Credits.strip()))
        if IsTestSeries(self._seriesname):
            file=AddNoindex(file)

        # Build a rich plain-text description from the top-of-page text
        plain_top=RemoveAllHTMLTags(self.Toptext).strip() if self.Toptext else ""
        if len(plain_top) > 220:
            plain_top=plain_top[:217]+"..."
        if plain_top:
            description=plain_top
        else:
            description=f"{conname}, part of the {self._seriesname} convention series."
        if self.Credits.strip():
            description+=f" Publications provided by {self.Credits.strip()}."
        description+=f" From fanac.org, the Science Fiction Fan History Archive."

        # Keywords: con name, series, publication titles (up to 5), standard tags
        pub_titles=[r.DisplayTitle for r in self.ConInstanceRows
                    if not r.IsTextRow and not r.IsLinkRow and r.DisplayTitle][:5]
        keywords=", ".join(filter(None,
            [conname, self._seriesname] + pub_titles +
            ["SF", "Science Fiction", "Convention", "science fiction convention", "fan history", "fanac.org", "fanzine"]))

        file=file.replace("fanac-meta-description", html.escape(description))
        file=file.replace("fanac-meta-keywords",    html.escape(keywords))

        file=SubstituteHTML(file, "fanac-instance", fancylink)
        file=SubstituteHTML(file, "fanac-stuff", self.Toptext)

        # Fill in the top buttons. Fancyclopedia 3 -> the owning con's Fancy page (RootConName == conname
        # for a CIP). Second button: a con instance shows "All {series}s"; a sub-page shows its owning con
        # and links back to that con's page.
        s=f"<button onclick=\"window.location.href='https://fancyclopedia.org/{WikiPagenameToWikiUrlname(self.RootConName)}'\"> Fancyclopedia 3 </button>&nbsp;&nbsp;"
        if self.IsSubPage:
            rooturl=f"https://www.fanac.org/conpubs/{quote(self.RootSeriesName, safe='')}/{quote(self.RootConName, safe='')}/index.html"
            s+=f"<button onclick=\"window.location.href='{rooturl}'\">{html.escape(self.RootConName)}</button>"
        else:
            s+=f"<button onclick=\"window.location.href='../index.html'\">All {self._seriesname}s</button>"
        file=SubstituteHTML(file, "fanac-topbuttons", s)


        file=SubstituteHTML(file, "fanac-date", datetime.now().strftime("%A %B %d, %Y  %I:%M:%S %p")+" EST")
        if len(self.Credits.strip()) > 0:
            file=SubstituteHTML(file, "fanac-credits", html.escape(self.Credits.strip()))

        def FormatSizes(row: ConInstanceRow) -> str:
            info=""
            if row.Size > 0 or row.Pages > 0:
                info="<small>("
                if row.Size > 0:
                    info+="{:,.1f}".format(row.Size)+'&nbsp;MB'
                if row.Pages > 0:
                    if row.Size > 0:
                        info+="; "
                    info+=str(row.Pages)+" pp"
                info+=")</small>"
            return info

        # Now construct the table which we'll then substitute.
        newtable='<ul id="conpagetable">\n'
        for i, row in enumerate(self.ConInstanceRows):
            if row.IsTextRow:
                text=f"{row.SourceFilename} {row.SiteFilename} {row.DisplayTitle} {row.Notes}"
                newtable+=f'    </ul><b>{html.escape(text.strip())}</b><ul id="conpagetable">\n'
            elif row.IsLinkRow:
                newtable+=f'    <li id="conpagetable">{FormatLink(row.SiteFilename, row.DisplayTitle)}</li>\n'
            elif row.IsSubPageRow:
                # A sub-page link. Created (has a target folder) -> folder-icon link to its index.html;
                # not yet created (no folder) -> plain unlinked text, exactly like an unlinked con row on
                # a ConSeries page. The icon is decorative and is never parsed back.
                if row.SiteFilename.strip():
                    # Hidden roll-up marker: how far this whole sub-page has been verified (invisible; lets the
                    # owning con be certified complete, and a site-wide run skip the sub-page, without opening it).
                    dmark=f"<!--d={row.DoneCipVersion}.{row.DonePdfVersion}-->" if (row.DoneCipVersion or row.DonePdfVersion) else ""
                    newtable+=f'    <li id="conpagetable">{dmark}{_SUBPAGE_ICON}{FormatLink(_EncodePathChars(row.SiteFilename.strip())+"/index.html", row.DisplayTitle.strip())}'
                else:
                    newtable+=f'    <li id="conpagetable">{html.escape(row.DisplayTitle.strip())}'
                if len(row.Notes) > 0:
                    newtable+=f"&nbsp;&nbsp;({html.escape(row.Notes)})"
                newtable+="</li>\n"
            else:
                s=row.DisplayTitle
                parts=os.path.splitext(row.DisplayTitle)
                if parts[1].lower() in [".pdf", ".jpg", ".png", ".doc", ".docx", ".xlsx", ".xls"]:
                    s=parts[0]
                # Hidden marker: the header version this PDF was last stamped to (so a later run can tell it's
                # already current without downloading the file). Invisible; only emitted when known.
                hvmark=f"<!--hv={row.HeaderVersion}-->" if row.HeaderVersion > 0 else ""
                newtable+='    <li id="conpagetable">'+hvmark+FormatLink(_EncodePathChars(row.SiteFilename), s.strip())

                val=FormatSizes(row)
                if len(val) > 0:
                    newtable+='&nbsp;&nbsp;'+val
                newtable+='\n'

                # Notes
                if len(row.Notes) > 0:
                    newtable+=f"&nbsp;&nbsp;({html.escape(row.Notes)})"
                newtable+="</li>\n"
        newtable+="</ul>\n"
        newtable+="  </table>\n"

        file=SubstituteHTML(file, "fanac-table", newtable)

        file=SubstituteHTML(file, "fanac-copyright", datetime.now().strftime("%y"))

        def UpdateButton(file: str, target: str, series: str, URLname: str) -> str:
            if URLname == "first" or URLname == "last" or URLname == "":
                if URLname == "":
                    URLname="first" if "prev" in target else "last"
                button_html=f"<button>{html.escape(URLname)}</button>"
            else:
                # Percent-encode the path segments: a literal apostrophe (e.g. "Conspiracy '87") or other
                # special character would otherwise terminate the single-quoted JS string and kill the
                # button. Double-quote the onclick attribute so the result is valid HTML.
                url=f"https://www.fanac.org/conpubs/{quote(series, safe='')}/{quote(URLname, safe='')}/index.html"
                # The arrow sits in its own <span class="navarrow"> so that reading the page back can strip it
                # off and recover the bare con name: "Boskone 3 «" for prev and "» Boskone 5" for next.
                if "prev" in target:
                    label=f'{html.escape(URLname)} <span class="navarrow" style="font-size:150%">&laquo;</span>'
                else:
                    label=f'<span class="navarrow" style="font-size:150%">&raquo;</span> {html.escape(URLname)}'
                button_html=f"<button onclick=\"window.location.href='{url}'\">{label}</button>"

            return SubstituteHTML(file, target, button_html)

        # Update the prev/next-con nav buttons. A sub-page is not part of a con-series sequence, so it has
        # no prev/next: blank the whole nav block. (Template-ConPage.html already wraps it in this tag.)
        if self.IsSubPage:
            file=SubstituteHTML(file, "fanac-nextprevbuttons", "")
        else:
            file=UpdateButton(file, "fanac-prevCon", self._seriesname, self.PrevConInstanceName)
            file=UpdateButton(file, "fanac-nextCon", self._seriesname, self.NextConInstanceName)

        # The page's server directory. For a con instance this is "/{series}/{con}"; for a sub-page it is
        # the deeper parent path the ConInstance was created with (FTPSeriesRootPath/conname).
        pagedir=f"{self.FTPSeriesRootPath}/{conname}"
        # Make a backup of the existing index file
        if not FTP().BackupServerFile(f"{pagedir}/index.html"):
            Log(f"ConInstance.Upload(): Could not back up server file {pagedir}/index.html")
            return False

        if not FTP().PutFileAsString(pagedir, "index.html", file, create=True):
            Log(f"Upload failed: {pagedir}/index.html")
            MessageBox(f"OnUploadConInstancePage: Upload failed: {pagedir}/index.html")
            return False

        return True



#####################################################################################################
#####################################################################################################
# The Datasource for a ConInstanceDialogClass
class ConInstanceDatasource(GridDataSource):

    def __init__(self):
        GridDataSource.__init__(self)
        self._colDefs: ColDefinitionsList=ColDefinitionsList([
            ColDefinition("Display Name", Width=75),
            ColDefinition("Source File Name", Width=100, IsEditable=IsEditable.Maybe),
            ColDefinition("Site Name", Type="url", Width=75),
            ColDefinition("Pages", Type="int", IsEditable=IsEditable.Maybe),
            ColDefinition("Size (MB)", Type="float", IsEditable=IsEditable.Maybe),
            ColDefinition("Notes", Width=150)
        ])
        self._coninstanceRows: list[ConInstanceRow]=[]  # This supplies the Rows property that GridDataSource needs
        self._name: str=""
        self._specialTextColor: Color|None=None



    def __hash__(self) -> int:
        s=self._colDefs.Signature()+hash(self._name.strip())+hash(self._specialTextColor)
        return s+sum([x.Signature()*(i+1) for i, x in enumerate(self._coninstanceRows)])
    def Signature(self) -> int:
        return self.__hash__()


    @property
    def CanMoveColumns(self) -> bool:
        return False    # We don't allow moving columns

    @property        
    def Rows(self) -> list:
        return self._coninstanceRows
    @Rows.setter
    def Rows(self, rows: list) -> None:        
        self._coninstanceRows=rows

    @property        
    def ColDefs(self) -> ColDefinitionsList:
        return self._colDefs

    @property
    def TextAndHrefCols(self) -> tuple[int, int]:
        return self.ColHeaderIndex("Display Name"), self.ColHeaderIndex("Site Name")    # These are the cols to be used for link text and href

    @property        
    def Name(self) -> str:
        return self._name
    @Name.setter
    def Name(self, val: str) -> None:        
        self._name=val

    @property        
    def NumRows(self) -> int:
        return len(self._coninstanceRows)

    def __getitem__(self, index) -> ConInstanceRow:
        return self._coninstanceRows[index]

    def __setitem__(self, index, value: ConInstanceRow) -> None:
        self._coninstanceRows[index]=value

    @property        
    def SpecialTextColor(self) -> Color|None:
        return self._specialTextColor
    @SpecialTextColor.setter
    def SpecialTextColor(self, val: Color|None) -> None:        
        self._specialTextColor=val

    def InsertEmptyRows(self, index: int, num: int=1) -> None:        
        if num <= 0:
            return
        if index > len(self.Rows):
            index=len(self.Rows)
        self.Rows=self.Rows[:index]+[ConInstanceRow() for _ in range(num)]+self.Rows[index:]


