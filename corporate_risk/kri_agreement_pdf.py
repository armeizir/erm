"""Printable BA from the archived Word copy (not signed evidence)."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

def pdf_from_word(word):
    from docx import Document
    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (BaseDocTemplate, PageTemplate, Frame, Paragraph,
                                    Spacer, Table, LongTable, TableStyle, PageBreak,
                                    NextPageTemplate)
    archived=Document(BytesIO(word))
    ps=archived.paragraphs
    if len(archived.tables)!=2 or len(ps)<20 or not ps[3].text.startswith("Nomor:"):
        raise ValueError("Arsip BA tidak sesuai template Rev. 02")
    # The historical format has the signature table first. The new format places
    # the 11-column KRI matrix inside Section III, before the signature table.
    new_format=len(archived.tables[0].columns)==11
    matrix,sig=archived.tables if new_format else archived.tables[::-1]
    if len(sig.rows)!=4 or len(matrix.columns)!=(11 if new_format else 9):
        raise ValueError("Struktur tabel BA tidak sesuai")
    sign_idx=next(i for i,p in enumerate(ps) if p.text.startswith("Pengesahan BA Nomor:"))
    append_idx=None if new_format else next(i for i,p in enumerate(ps) if p.text.startswith("LAMPIRAN"))
    fontdir=Path(reportlab.__file__).resolve().parent/"fonts"
    for name,file in (("BAKriRegular","Vera.ttf"),("BAKriBold","VeraBd.ttf")):
        pdfmetrics.registerFont(TTFont(name,str(fontdir/file)))
    regular="BAKriRegular"; bold="BAKriBold"
    normal=ParagraphStyle("body",fontName=regular,fontSize=9.8 if new_format else 10.2,leading=12 if new_format else 14.0,spaceAfter=3 if new_format else 4,alignment=TA_JUSTIFY)
    heading=ParagraphStyle("section",parent=normal,fontName=bold,fontSize=10.5,spaceBefore=6 if new_format else 8,spaceAfter=3 if new_format else 4,alignment=0,keepWithNext=True)
    title=ParagraphStyle("title",fontName=bold,fontSize=14,leading=18,alignment=TA_CENTER,spaceAfter=2,keepWithNext=True)
    subtitle=ParagraphStyle("subtitle",parent=normal,alignment=TA_CENTER,spaceAfter=8 if new_format else 12,keepWithNext=True)
    small=ParagraphStyle("appendix",fontName=regular,fontSize=9,leading=12,spaceAfter=6)
    cell=ParagraphStyle("cell",fontName=regular,fontSize=8.2,leading=10.5,splitLongWords=True)
    center=ParagraphStyle("cellcenter",parent=cell,alignment=TA_CENTER)
    head=ParagraphStyle("tablehead",parent=center,fontName=bold)
    sign_title=ParagraphStyle("sign_title",parent=normal,fontName=bold,alignment=TA_CENTER)
    sign_role=ParagraphStyle("sign_role",parent=normal,alignment=TA_CENTER)
    sign_name=ParagraphStyle("sign_name",parent=sign_role,fontName=bold)
    def para(value,style=normal):
        return Paragraph(escape(str(value or "")).replace("\n","<br/>"),style)
    out=BytesIO()
    doc=BaseDocTemplate(out,pagesize=A4,title=ps[1].text,author="PT PLN Batam — PRISMA",
                        leftMargin=45,rightMargin=45,topMargin=45,bottomMargin=40)
    def page(c,d):
        w,h=c._pagesize
        c.setFont(regular,8)
        c.setFillColor(colors.HexColor("#4a4a4a"))
        # Number may be long; restrict footer width and preserve full number in body.
        number=ps[3].text
        if len(number)>90:number=number[:87]+"..."
        c.drawString(32,20,number)
        c.drawRightString(w-32,20,f"Halaman {d.page}")
    portrait=Frame(45,40,A4[0]-90,A4[1]-85,id="main",leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
    ls=landscape(A4)
    wide=Frame(30,40,ls[0]-60,ls[1]-75,id="wide",leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="portrait",frames=portrait,pagesize=A4,onPage=page),
                          PageTemplate(id="landscape",frames=wide,pagesize=ls,onPage=page)])
    story=[]
    wide=new_format and len(archived.sections)>1
    def matrix_v2():
        size=8 if wide else 7
        st=ParagraphStyle("v2cell",fontName=regular,fontSize=size,leading=size+1,splitLongWords=True)
        mid=ParagraphStyle("v2center",parent=st,alignment=TA_CENTER)
        header=ParagraphStyle("v2head",parent=mid,fontName=bold)
        white=ParagraphStyle("v2white",parent=header,textColor=colors.white)
        data=[]
        for i,r in enumerate(matrix.rows):
            data.append([para(c.text,(white if j in (3,5) else header) if i==0 else mid if j in (2,3,4,5,6,10) else st) for j,c in enumerate(r.cells)])
        width=ls[0]-60 if wide else A4[0]-90
        tab=LongTable(data,colWidths=[width*f for f in (.075,.235,.06,.064,.064,.064,.075,.075,.115,.113,.06)],repeatRows=1,splitByRow=1,splitInRow=1)
        tab.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#D9D9D9")),
            ("BACKGROUND",(3,0),(3,0),colors.HexColor("#70AD47")),("BACKGROUND",(4,0),(4,0),colors.HexColor("#FFC000")),("BACKGROUND",(5,0),(5,0),colors.HexColor("#FF0000")),
            ("GRID",(0,0),(-1,-1),.45,colors.black),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",(0,0),(-1,-1),2),("RIGHTPADDING",(0,0),(-1,-1),2),
            ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3)]))
        return tab
    inserted=False
    for i,p in enumerate(ps[:sign_idx]):
        t=p.text.strip()
        if not t:continue
        if i<3:style=title
        elif i==3:style=subtitle
        elif t.startswith(("I. ","II. ","III.","IV.","Keterangan:")):style=heading
        else:style=normal
        if wide and t.startswith("III."):
            story.extend([NextPageTemplate("landscape"),PageBreak()])
        story.append(para(t,style))
        if new_format and t.startswith("Risiko #"):
            story.extend([matrix_v2(),Spacer(1,4)])
            inserted=True
    if new_format and not inserted:
        raise ValueError("Bagian III BA tidak ditemukan")
    if wide:story.append(NextPageTemplate("portrait"))
    story.extend([PageBreak(),para(ps[sign_idx].text,subtitle),
                  para(sig.cell(0,0).text.strip(),sign_title),Spacer(1,8)])
    def sign_block(row,col):
        lines=[p.text.strip() for p in sig.cell(row,col).paragraphs if p.text.strip()]
        return [para(t,sign_title if i==0 else sign_role) for i,t in enumerate(lines[:-1])]+[Spacer(1,66),para(lines[-1],sign_name)]
    signatures=Table([[sign_block(1,0),sign_block(1,1)]],colWidths=[(A4[0]-90)/2]*2)
    signatures.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8)]))
    story.extend([signatures,Spacer(1,30),para(sig.cell(2,0).text.strip(),sign_title),Spacer(1,8)])
    directors=Table([[sign_block(3,0),sign_block(3,1)]],colWidths=[(A4[0]-90)/2]*2)
    directors.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8)]))
    story.append(directors)
    if new_format:
        doc.build(story)
        return out.getvalue()
    story.extend([NextPageTemplate("landscape"),PageBreak(),para(ps[append_idx].text,heading),para(ps[append_idx+1].text,small)])
    data=[]
    for i,r in enumerate(matrix.rows):
        data.append([para(c.text,head if i==0 else center if j in (0,2,6) else cell) for j,c in enumerate(r.cells)])
    widths=[(ls[0]-60)*v/100 for v in (4,30,7,9,9,9,7,12,13)]
    tab=LongTable(data,colWidths=widths,repeatRows=1,splitByRow=1,splitInRow=1)
    tab.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#e6edf2")),
        ("BACKGROUND",(3,0),(3,0),colors.HexColor("#dcebd8")),
        ("BACKGROUND",(4,0),(4,0),colors.HexColor("#fff0bd")),
        ("BACKGROUND",(5,0),(5,0),colors.HexColor("#f2d7d9")),
        ("GRID",(0,0),(-1,-1),0.45,colors.HexColor("#565656")),
        ("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),4),
        ("RIGHTPADDING",(0,0),(-1,-1),4),("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4)]))
    story.extend([tab,Spacer(1,6)])
    for p in ps[append_idx+2:]:
        if p.text.strip():story.append(para(p.text,small))
    doc.build(story)
    return out.getvalue()
