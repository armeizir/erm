"""Draft export engines. No ORM operations, network requests or file writes."""
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from itertools import zip_longest
from pathlib import Path
import re
from .inherent_style import KEY, COLUMN_RATIOS, palette

class ExportError(ValueError):
    pass

def label(e):
    s=e['section']
    return f'{s.code} {s.title}' if s.code[:1].isdigit() else s.title

def toc_label(item):
    return (item['code']+' ' if item['code'][:1].isdigit() else '')+item['title']

def caption(item):
    return f"{item['label']} {item['number']} — {item['block'].caption}"

class Narrative(HTMLParser):
    """Parse already sanitized V1.4 text into paragraphs and emphasis runs."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paras=[]; self.runs=[]; self.tags=[]; self.lists=[]; self.align='left'
    def flush(self):
        if self.runs and any(t.strip() for t,_ in self.runs):
            self.paras.append((self.align,self.runs))
        self.runs=[];self.align='left'
    def handle_starttag(self,tag,attrs):
        if tag in ('p','div','li','blockquote','h1','h2','h3','h4','h5','h6'):
            self.flush()
            style=dict(attrs).get('style','') or ''
            m=re.search(r'text-align\s*:\s*(left|right|center|justify)',style)
            if m:self.align=m.group(1)
            if tag=='li':
                if self.lists and self.lists[-1][0]=='ol':
                    self.lists[-1][1]+=1
                    self.runs.append((str(self.lists[-1][1])+'. ',()))
                else:self.runs.append(('• ',()))
        if tag in ('ol','ul'):
            self.flush();self.lists.append([tag,0])
        if tag=='br':self.runs.append(('\n',()))
        if tag in ('b','strong','i','em','u','s','sub','sup','h1','h2','h3','h4','h5','h6'):
            self.tags.append(tag)
    def handle_endtag(self,tag):
        if tag in self.tags:self.tags.remove(tag)
        if tag in ('ol','ul'):
            self.flush()
            if self.lists:self.lists.pop()
        if tag in ('p','div','li','blockquote','h1','h2','h3','h4','h5','h6'):self.flush()
    def handle_data(self,data):
        if data:self.runs.append((data,tuple(self.tags)))
    def handle_startendtag(self,tag,attrs):self.handle_starttag(tag,attrs);self.handle_endtag(tag)

def narrative(value):
    parser=Narrative()
    parser.feed(str(value or ''));parser.close();parser.flush()
    return parser.paras


class PdfNarrative(HTMLParser):
    """PDF-specific paragraph and list layout."""
    blocks = (
        'p','div','li','blockquote',
        'h1','h2','h3','h4','h5','h6'
    )
    emphasis = (
        'b','strong','i','em','u','s','sub','sup',
        'h1','h2','h3','h4','h5','h6'
    )

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paras = []
        self.runs = []
        self.tags = []
        self.context = []
        self.lists = []
        self.items = []

    def flush(self):
        runs = self.runs
        self.runs = []

        if not any(t.strip() for t, _ in runs):
            return

        txt = ''.join(t for t, _ in runs).strip()

        heading = any(
            tag in self.emphasis[8:]
            for tag, _ in self.context
        )

        heading = heading or (
            (len(txt) > 2 and 'A' <= txt[0] <= 'Z' and txt[1] == '.' and txt[2].isspace())
            and all(
                set(tags) & {'b', 'strong'}
                for t, tags in runs if t.strip()
            )
        )

        align = next(
            (a for _, a in reversed(self.context) if a),
            None
        )

        depth = 0
        marker = None

        if self.items:
            depth, marker = self.items[-1]
            self.items[-1][1] = None

        self.paras.append((
            align or ('left' if heading else 'justify'),
            runs, depth, marker, heading
        ))

    def handle_starttag(self, tag, attrs):
        if tag in self.blocks or tag in ('ol', 'ul'):
            self.flush()

            m = re.search(
                r'text-align\s*:\s*(left|right|center|justify)',
                dict(attrs).get('style', '') or '',
                re.I
            )

            self.context.append((
                tag,
                m.group(1).lower() if m else None
            ))

        if tag in ('ol', 'ul'):
            self.lists.append([tag, 0])

        if tag == 'li':
            if self.lists and self.lists[-1][0] == 'ol':
                self.lists[-1][1] += 1
                marker = str(self.lists[-1][1]) + '.'
            else:
                marker = '•'

            self.items.append([
                max(1, len(self.lists)), marker
            ])

        if tag == 'br':
            self.runs.append((chr(10), ()))

        if tag in self.emphasis:
            self.tags.append(tag)

    def handle_endtag(self, tag):
        if tag in self.blocks or tag in ('ol', 'ul'):
            self.flush()

            if tag == 'li' and self.items:
                self.items.pop()

            if tag in ('ol', 'ul') and self.lists:
                self.lists.pop()

            for i in range(len(self.context)-1, -1, -1):
                if self.context[i][0] == tag:
                    self.context.pop(i)
                    break

        if tag in self.tags:
            self.tags.remove(tag)

    def handle_data(self, data):
        if data:
            self.runs.append((data, tuple(self.tags)))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def pdf_narrative(value):
    parser = PdfNarrative()
    parser.feed(str(value or ''))
    parser.close()
    parser.flush()
    return parser.paras


def roman(n):
    out=''
    for i,s in ((1000,'m'),(900,'cm'),(500,'d'),(400,'cd'),(100,'c'),(90,'xc'),(50,'l'),(40,'xl'),(10,'x'),(9,'ix'),(5,'v'),(4,'iv'),(1,'i')):
        q,n=divmod(n,i);out+=s*q
    return out

def page_label(page,body_start):
    if page is None:return '—'
    if page==1:return ''
    return str(page-body_start+1) if body_start and page>=body_start else roman(page-1)

def record_rows(rows):
    return [[(h or 'Kolom tambahan',v if v is not None else '') for h,v in zip_longest(rows[0],r,fillvalue='')] for r in rows[1:]] if rows else []

def notes(item):
    b=item['block']
    return [x for x in ('Sumber: '+b.source_note if b.source_note else '',(b.source_meta or {}).get('definition','')) if x]

def section_index(data):
    return {e['section'].code:e['anchor'] for e in data['entries']}

def validate(data):
    codes=section_index(data)
    if not all(k in codes for k in ('F01','F02','F03','F04','1')):
        raise ExportError('Struktur buku belum lengkap.')
    if len(data['entries'])>100 or sum(len(e['blocks']) for e in data['entries'])>500:
        raise ExportError('Batas ukuran buku terlampaui; bagi menjadi edisi/lampiran terpisah.')
    total=0; sizes=0
    for e in data['entries']:
        for item in e['blocks']:
            b=item['block']
            if b.kind=='image':
                if not item.get('image_bytes'):raise ExportError('Gambar pada buku tidak tersedia.')
                sizes+=len(item['image_bytes'])
            else:total+=sum(len(r) for r in b.rows)
    if total>40000 or sizes>35*1024*1024:raise ExportError('Ukuran blok melebihi batas ekspor.')

def pdf_export(book,data):
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_LEFT,TA_CENTER,TA_RIGHT,TA_JUSTIFY
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, LongTable, TableStyle, Image
    import reportlab
    validate(data)
    approval=data.get('approval')
    status='DISAHKAN' if approval else 'DRAFT'
    fonts=Path(reportlab.__file__).parent/'fonts'
    for name,file in [('RB','Vera.ttf'),('RB-B','VeraBd.ttf'),('RB-I','VeraIt.ttf'),('RB-BI','VeraBI.ttf')]:
        if name not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont(name,str(fonts/file)))
    pdfmetrics.registerFontFamily('RB',normal='RB',bold='RB-B',italic='RB-I',boldItalic='RB-BI')
    teal=colors.HexColor('#155f73'); ink=colors.HexColor('#183e4b'); gray=colors.HexColor('#54636c')
    W=A4[0]-36*mm-12
    body_key=section_index(data)['1']
    normal=ParagraphStyle('n',fontName='RB',fontSize=10.3,leading=15,spaceAfter=7,wordWrap='CJK')
    small=ParagraphStyle('s',parent=normal,fontSize=8.1,leading=11,spaceAfter=3)
    head=ParagraphStyle('h',parent=normal,fontName='RB-B',fontSize=16,leading=21,textColor=ink,spaceBefore=12,spaceAfter=9,keepWithNext=True)
    sub=ParagraphStyle('h2',parent=head,fontSize=12.2,leading=16,spaceBefore=9)
    cap=ParagraphStyle('c',parent=normal,fontName='RB-B',textColor=teal,keepWithNext=True)
    idx=ParagraphStyle('index',parent=normal,fontSize=10,leading=14,spaceAfter=1)
    cell=ParagraphStyle('cell',parent=small,spaceAfter=0)
    white=ParagraphStyle('white',parent=cell,textColor=colors.white)
    hdr=ParagraphStyle('hdr',parent=cell,fontName='RB-B',textColor=colors.white)
    def p(v,style=normal,anchor=None,raw=False):
        text=str(v if v is not None else '')
        obj=Paragraph(text if raw else escape(text).replace('\n','<br/>'),style)
        if anchor:obj.rb_anchor=anchor
        return obj
    def narr(e):
        result=[]
        for align,runs,depth,marker,is_heading in pdf_narrative(e['narrative']):
            pieces=[]
            for text,tags in runs:
                s=escape(text).replace('\n','<br/>')
                for tag,group in [('b',('b','strong','h1','h2','h3','h4','h5','h6')),('i',('i','em')),('u',('u',)),('strike',('s',)),('sub',('sub',)),('super',('sup',))]:
                    if set(tags)&set(group):s='<'+tag+'>'+s+'</'+tag+'>'
                pieces.append(s)
            indent = min(depth, 8) * 22

            style = ParagraphStyle(
                'narrative',
                parent=normal,
                fontSize=11,
                leading=12.65,
                spaceBefore=6 if is_heading else 0,
                spaceAfter=3 if depth else 6,
                wordWrap=None,
                alignment={
                    'left': TA_LEFT,
                    'center': TA_CENTER,
                    'right': TA_RIGHT,
                    'justify': TA_JUSTIFY
                }[align],
                leftIndent=indent,
                firstLineIndent=0,
                bulletIndent=max(0, indent-22),
                bulletFontName='RB',
                bulletFontSize=11,
                keepWithNext=is_heading,
            )

            result.append(
                Paragraph(
                    ''.join(pieces),
                    style,
                    bulletText=marker
                )
            )
        if not result and e['section'].required:result.append(p('Narasi belum dilengkapi.',small))
        if e['section'].source_note:result.append(p('Referensi: '+e['section'].source_note,small))
        return result
    class Doc(SimpleDocTemplate):
        def __init__(self,*a,**kw):
            self.anchors={}
            super().__init__(*a,**kw)
        def afterFlowable(self,f):
            key=getattr(f,'rb_anchor',None)
            if key:
                self.anchors[key]=self.page
                self.canv.bookmarkPage(key)
    def grid(item):
        rows=item['block'].rows
        if not rows:return [p('Tabel belum berisi data.',small)]
        if item['wide']:
            out=[]
            for i,record in enumerate(record_rows(rows),1):
                out.append(p(f'Rekam {i}',cap))
                for k,v in record:
                    out.append(p('<b>'+escape(str(k))+'</b>: '+escape(str(v)).replace('\n','<br/>'),small,raw=True))
            return out
        width=max(len(r) for r in rows)
        matrix=[];style=[('BACKGROUND',(0,0),(-1,0),teal),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#c9d4d9')),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4)]
        for i,r in enumerate(rows):
            a=list(r)+['']*(width-len(r));rr=[]
            for j,v in enumerate(a):
                occupied=item['source_key'] in ('inherent_map','residual_map') and 1<=i<=5 and 1<=j<=5 and str(v) not in ('','—')
                painted=palette(
                    item['source_key'],item['block'].source_meta,i,j
                )
                if painted:
                    style.append(('BACKGROUND',(j,i),(j,i),colors.HexColor(painted[0])))
                    ps=ParagraphStyle(
                        'riskcell',parent=cell,fontName='RB-B',
                        textColor=colors.HexColor(painted[1])
                    )
                    rr.append(p(v,ps))
                else:
                    if occupied:style.append(('BACKGROUND',(j,i),(j,i),teal))
                    elif i and i%2==0:style.append(('BACKGROUND',(j,i),(j,i),colors.HexColor('#f2f6f7')))
                    rr.append(p(v,hdr if i==0 else white if occupied else cell))
            matrix.append(rr)
        widths=(
            [W*r for r in COLUMN_RATIOS]
            if item['source_key']==KEY and width==4
            else [W/width]*width
        )
        return [LongTable(matrix,colWidths=widths,repeatRows=1,splitByRow=1,splitInRow=1,style=TableStyle(style),hAlign='LEFT')]
    def content(e):
        result=narr(e)
        for item in e['blocks']:
            result.append(p(caption(item),cap,item['anchor']))
            if item['block'].kind=='image':
                img=Image(BytesIO(item['image_bytes']))
                factor=min(W/img.imageWidth,155*mm/img.imageHeight,1)
                img.drawWidth=img.imageWidth*factor;img.drawHeight=img.imageHeight*factor
                result.append(img)
            else:result.extend(grid(item))
            result.extend(p(n,small) for n in notes(item))
        return result
    def index(rows,mapping,body_start):
        if not rows:return [p('Belum tersedia.',small)]
        out=[]
        for title,key,depth in rows:
            name='&nbsp;'*(depth*4)+escape(title)
            if key in mapping:name='<link href="#'+key+'">'+name+'</link>'
            out.append([p(name,idx,raw=True),p(page_label(mapping.get(key),body_start),idx)])
        t=LongTable(out,colWidths=[W-18*mm,18*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,-1),.25,colors.HexColor('#d1dce0'))]),hAlign='LEFT')
        return [t]
    def story(mapping,body_start):
        result=[]
        for e in data['entries']:
            code=e['section'].code
            if code=='F01':
                result.extend([Spacer(1,34*mm),p('PT PLN BATAM · MANAJEMEN RISIKO',cap),Spacer(1,10*mm),p(book.title,ParagraphStyle('cover',parent=head,fontSize=30,leading=37),e['anchor']),p(book.year,ParagraphStyle('year',parent=head,fontSize=42,leading=49,textColor=teal)),p(f'{status} · {book.edition}',cap),Spacer(1,10*mm),p('Profil sumber: '+str(book.profile),normal)])
                result.extend(content(e));continue
            if code in ('F02','F03','F04','1','2','L01'): result.append(PageBreak())
            result.append(p(label(e),head if e['section'].kind=='heading' or not code[:1].isdigit() else sub,e['anchor']))
            if code=='F02':
                if not approval:result.append(p('Dokumen draft — belum ada pengesahan elektronik.',small))
                else:
                    result.append(p('Pengesahan melalui akun internal PRISMA. Bukan tanda tangan elektronik tersertifikasi.',small))
                    for event in approval['events']:
                        result.append(p(event['role']+' — '+event['name']+' — '+event['at'],normal))
                    result.append(p('Putaran: '+approval['uid'],small))
                    result.append(p('SHA-256 konten: '+approval['content_hash'],small))
                    from reportlab.graphics.barcode.qr import QrCodeWidget
                    from reportlab.graphics.shapes import Drawing
                    widget=QrCodeWidget(approval['url'])
                    x0,y0,x1,y1=widget.getBounds()
                    size=34*mm
                    drawing=Drawing(size,size,transform=[size/(x1-x0),0,0,size/(y1-y0),0,0])
                    drawing.add(widget);result.append(drawing)
                    result.append(p('Verifikasi resmi (login PRISMA): '+approval['url'],small))
            if code=='F03':result.extend(index([(toc_label(x),x['anchor'],x['depth']) for x in data['toc']],mapping,body_start))
            if code=='F04':result.extend(index([(f"Gambar {x['number']} — {x['caption']}",x['anchor'],0) for x in data['figures']],mapping,body_start))
            result.extend(content(e))
            if code=='F04':
                result.append(PageBreak());result.append(p('Daftar Tabel',head,'list-tables'))
                result.extend(index([(f"Tabel {x['number']} — {x['caption']}",x['anchor'],0) for x in data['tables']],mapping,body_start))
        return result
    def on_page(c,doc,body_start):
        if doc.page==1:return
        c.saveState();c.setFont('RB',8);c.setFillColor(gray)
        c.drawString(18*mm,A4[1]-12*mm,f'PT PLN Batam | Buku Profil Risiko {book.year} | {status} {book.edition}')
        c.line(18*mm,14*mm,A4[0]-18*mm,14*mm)
        c.drawRightString(A4[0]-18*mm,9*mm,page_label(doc.page,body_start))
        c.restoreState()
    # Build until all index destinations and body start are stable.
    previous={};start=None
    for _ in range(8):
        buf=BytesIO()
        d=Doc(buf,pagesize=A4,rightMargin=18*mm,leftMargin=18*mm,topMargin=19*mm,bottomMargin=19*mm,title=str(book.title),author='PT PLN Batam',subject=status+' Profil Risiko')
        cb=lambda c,doc:on_page(c,doc,start)
        d.build(story(previous,start),onFirstPage=cb,onLaterPages=cb)
        current=d.anchors;new_start=current.get(body_key)
        if not new_start:raise ExportError('Halaman awal bab utama tidak ditemukan.')
        if current==previous and new_start==start:
            return buf.getvalue(),{k:page_label(v,start) for k,v in current.items()}
        previous=current;start=new_start
    raise ExportError('Paginasi PDF tidak stabil. Kurangi ukuran blok atau pisahkan lampiran.')

def docx_export(book,data):
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm,Pt,RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from PIL import Image as PILImage
    validate(data)
    doc=Document()
    normal=doc.styles['Normal'];normal.font.name='Arial';normal.font.size=Pt(11)
    normal.paragraph_format.space_after=Pt(6)
    for name,size in [('Title',30),('Heading 1',16),('Heading 2',13),('Heading 3',12)]:
        st=doc.styles[name];st.font.name='Arial';st.font.size=Pt(size);st.font.color.rgb=RGBColor.from_string('155F73')
    bookmarks={}; counter=0
    def config(s,number=None):
        s.page_width=Mm(210);s.page_height=Mm(297)
        s.top_margin=Mm(19);s.bottom_margin=Mm(19);s.left_margin=Mm(18);s.right_margin=Mm(18)
        s.header_distance=Mm(8);s.footer_distance=Mm(8)
        s.header.is_linked_to_previous=False;s.footer.is_linked_to_previous=False
        if number:
            node=s._sectPr.find(qn('w:pgNumType'))
            if node is None:node=OxmlElement('w:pgNumType');s._sectPr.append(node)
            node.set(qn('w:fmt'),number);node.set(qn('w:start'),'1')
            s.header.paragraphs[0].text=f'PT PLN Batam | Buku Profil Risiko {book.year} | DRAFT {book.edition}'
            fp=s.footer.paragraphs[0];fp.alignment=WD_ALIGN_PARAGRAPH.RIGHT
            field(fp,'PAGE','1')
    def field(p,code,result='?'):
        begin=OxmlElement('w:fldChar');begin.set(qn('w:fldCharType'),'begin')
        r=p.add_run();r._r.append(begin)
        instr=OxmlElement('w:instrText');instr.set(qn('xml:space'),'preserve');instr.text=' '+code+' '
        p.add_run()._r.append(instr)
        sep=OxmlElement('w:fldChar');sep.set(qn('w:fldCharType'),'separate');p.add_run()._r.append(sep)
        p.add_run(result)
        end=OxmlElement('w:fldChar');end.set(qn('w:fldCharType'),'end');p.add_run()._r.append(end)
    def bookname(key):return 'RB_'+re.sub('[^A-Za-z0-9_]','_',key)
    def mark(p,key):
        nonlocal counter
        counter+=1
        name=bookname(key)
        start=OxmlElement('w:bookmarkStart');start.set(qn('w:id'),str(counter));start.set(qn('w:name'),name)
        end=OxmlElement('w:bookmarkEnd');end.set(qn('w:id'),str(counter))
        p._p.insert(1 if p._p.pPr is not None else 0,start);p._p.append(end)
        bookmarks[key]=name
    def heading(text,level,key=None):
        p=doc.add_heading(str(text),level=level)
        if key:mark(p,key)
        return p
    def add_note(text):
        p=doc.add_paragraph(str(text))
        for r in p.runs:r.font.size=Pt(9)
    def narr(e):
        paras=narrative(e['narrative'])
        for alignment,parts in paras:
            p=doc.add_paragraph()
            p.alignment={'left':WD_ALIGN_PARAGRAPH.LEFT,'right':WD_ALIGN_PARAGRAPH.RIGHT,'center':WD_ALIGN_PARAGRAPH.CENTER,'justify':WD_ALIGN_PARAGRAPH.JUSTIFY}[alignment]
            for text,tags in parts:
                r=p.add_run(text)
                r.bold=bool(set(tags)&{'b','strong','h1','h2','h3','h4','h5','h6'})
                r.italic=bool(set(tags)&{'i','em'});r.underline='u' in tags
                r.font.strike='s' in tags;r.font.subscript='sub' in tags;r.font.superscript='sup' in tags
        if not paras and e['section'].required:add_note('Narasi belum dilengkapi.')
        if e['section'].source_note:add_note('Referensi: '+e['section'].source_note)
    def shade(cell,fill):
        sh=OxmlElement('w:shd');sh.set(qn('w:fill'),fill);cell._tc.get_or_add_tcPr().append(sh)
    def grid(item):
        rows=item['block'].rows
        if not rows:add_note('Tabel belum berisi data.');return
        if item['wide']:
            for i,record in enumerate(record_rows(rows),1):
                p=doc.add_paragraph();p.add_run(f'Rekam {i}').bold=True
                p.paragraph_format.keep_with_next=True
                for k,v in record:
                    p=doc.add_paragraph();p.add_run(str(k)+': ').bold=True;p.add_run(str(v))
            return
        width=max(len(r) for r in rows)
        t=doc.add_table(rows=0,cols=width);t.style='Table Grid'
        custom=item['source_key']==KEY and width==4
        if custom:
            t.autofit=False
            for col,ratio in zip(t.columns,COLUMN_RATIOS):
                col.width=Mm(174*ratio)
        for i,row in enumerate(rows):
            rr=t.add_row()
            if i==0:
                node=OxmlElement('w:tblHeader');rr._tr.get_or_add_trPr().append(node)
            for j,v in enumerate(row):
                c=rr.cells[j];c.text=str(v)
                if custom:
                    c.width=Mm(174*COLUMN_RATIOS[j])
                painted=palette(
                    item['source_key'],item['block'].source_meta,i,j
                )
                occupied=item['source_key'] in ('inherent_map','residual_map') and 1<=i<=5 and 1<=j<=5 and str(v) not in ('','—')
                if painted:shade(c,painted[0].lstrip('#'))
                elif i==0 or occupied:shade(c,'155F73')
                elif i%2==0:shade(c,'F2F6F7')
                for p in c.paragraphs:
                    p.paragraph_format.space_after=Pt(2)
                    for r in p.runs:
                        r.font.size=Pt(9)
                        if painted:
                            r.font.color.rgb=RGBColor.from_string(painted[1].lstrip('#'))
                            r.bold=True
                        elif i==0 or occupied:
                            r.font.color.rgb=RGBColor.from_string('FFFFFF')
                            r.bold=True
    def content(e):
        narr(e)
        for item in e['blocks']:
            p=doc.add_paragraph();p.add_run(caption(item)).bold=True
            p.paragraph_format.keep_with_next=True;mark(p,item['anchor'])
            if item['block'].kind=='image':
                b=item['image_bytes']
                with PILImage.open(BytesIO(b)) as im:
                    w,h=im.size
                width=min(174,155*w/h)
                doc.add_picture(BytesIO(b),width=Mm(width))
            else:grid(item)
            for n in notes(item):add_note(n)
    def index(items):
        if not items:add_note('Belum tersedia.');return
        for title,key,depth in items:
            p=doc.add_paragraph()
            p.paragraph_format.left_indent=Mm(min(depth,3)*5)
            from docx.enum.text import WD_TAB_ALIGNMENT,WD_TAB_LEADER
            p.paragraph_format.tab_stops.add_tab_stop(Mm(170-min(depth,3)*5),WD_TAB_ALIGNMENT.RIGHT,WD_TAB_LEADER.DOTS)
            p.add_run(title+'\t')
            field(p,'PAGEREF '+bookname(key)+' \\h','?')
    config(doc.sections[0])
    for e in data['entries']:
        code=e['section'].code
        if code=='F01':
            doc.add_paragraph('PT PLN BATAM · MANAJEMEN RISIKO')
            heading(book.title,0,e['anchor']);heading(book.year,0)
            doc.add_paragraph(f'DRAFT · {book.edition}')
            doc.add_paragraph('Profil sumber: '+str(book.profile));content(e);continue
        if code=='F02':config(doc.add_section(WD_SECTION.NEW_PAGE),'lowerRoman')
        elif code=='1':config(doc.add_section(WD_SECTION.NEW_PAGE),'decimal')
        elif code in ('F03','F04','2','L01'):doc.add_page_break()
        heading(label(e),min(1+e['depth'],3),e['anchor'])
        if code=='F02':add_note('Dokumen draft — belum ada pengesahan elektronik.')
        if code=='F03':index([(toc_label(x),x['anchor'],x['depth']) for x in data['toc']])
        if code=='F04':index([(f"Gambar {x['number']} — {x['caption']}",x['anchor'],0) for x in data['figures']])
        content(e)
        if code=='F04':
            doc.add_page_break();heading('Daftar Tabel',1,'list-tables')
            index([(f"Tabel {x['number']} — {x['caption']}",x['anchor'],0) for x in data['tables']])
    node=doc.settings.element.find(qn('w:updateFields'))
    if node is None:node=OxmlElement('w:updateFields');doc.settings.element.append(node)
    node.set(qn('w:val'),'true')
    doc.core_properties.title=str(book.title);doc.core_properties.author='PT PLN Batam'
    doc.core_properties.subject='Draft Profil Risiko'
    buf=BytesIO();doc.save(buf);return buf.getvalue()
