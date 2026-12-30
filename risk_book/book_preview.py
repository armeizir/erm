"""Assemble an editable draft's read-only document presentation."""
from html import escape
from itertools import zip_longest
from html.parser import HTMLParser
from django.utils.safestring import mark_safe
from django.db.models import Prefetch
from .models import BookBlock

FIGURE_KEYS = frozenset(('inherent_map','residual_map','distribution'))
ALLOWED = frozenset(('p','div','span','strong','b','em','i','u','s','sub','sup','blockquote',
                     'ul','ol','li','h1','h2','h3','h4','h5','h6','br','hr'))
DROP = frozenset(('script','style','iframe','object','embed','svg','math','template','noscript'))
VOID = frozenset(('br','hr'))

class NarrativeParser(HTMLParser):
    """Only generate safe text markup; no remote assets, event handlers or URLs."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.stack=[]; self.skip=[]
    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag in DROP and tag!='embed': self.skip.append(tag)
            return
        if tag in DROP:
            if tag!='embed': self.skip.append(tag)
            return
        if tag not in ALLOWED: return
        css=''
        if tag in ('p','div','h1','h2','h3','h4','h5','h6'):
            style=dict(attrs).get('style') or ''
            for rule in style.split(';'):
                k,sep,v=rule.partition(':')
                if sep and k.strip().lower()=='text-align' and v.strip().lower() in ('left','right','center','justify'):
                    css=' style="text-align:'+v.strip().lower()+'"'
                    break
        self.parts.append('<'+tag+css+'>')
        if tag not in VOID: self.stack.append(tag)
    def handle_endtag(self,tag):
        if self.skip:
            if tag==self.skip[-1]: self.skip.pop()
            return
        if tag not in self.stack: return
        while self.stack:
            current=self.stack.pop()
            self.parts.append('</'+current+'>')
            if current==tag: break
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)
    def handle_data(self,data):
        if not self.skip: self.parts.append(escape(data,quote=False))
    def finish(self):
        self.close()
        while self.stack: self.parts.append('</'+self.stack.pop()+'>')
        return mark_safe(''.join(self.parts))

def safe_narrative(value):
    p=NarrativeParser()
    try:
        p.feed(str(value or ''))
        return p.finish()
    except (ValueError, AssertionError):
        return mark_safe(escape(str(value or '')))

def prepare_book(book, image_url):
    active=BookBlock.objects.filter(is_active=True).defer('image_data').order_by('position','pk')
    sections=book.sections.order_by('position','pk').prefetch_related(
        Prefetch('blocks',queryset=active,to_attr='document_blocks'))
    tables=[]; figures=[]; entries=[]; toc=[]
    for s in sections:
        entry={'section':s,'anchor':f'section-{s.pk}','narrative':safe_narrative(s.content),
               'blocks':[],'depth':s.code.count('.')}
        # Number in the same order as the document body, including front and appendix blocks.
        for b in s.document_blocks:
            key=(b.source_meta or {}).get('key','')
            is_figure=b.kind=='image' or key in FIGURE_KEYS
            listing=figures if is_figure else tables
            item={'block':b,'anchor':f'block-{b.pk}','source_key':key,
                  'number':len(listing)+1,'label':'Gambar' if is_figure else 'Tabel',
                  'image_url':image_url(s.pk,b.pk) if b.kind=='image' else '',
                  'wide':bool(b.kind=='table' and b.rows and len(b.rows[0])>8)}
            if item['wide']:
                header=b.rows[0]
                item['print_records']=[[(label or 'Kolom tambahan',val if val is not None else '') for label,val in zip_longest(header,r,fillvalue='')] for r in b.rows[1:]]
            listing.append({'anchor':item['anchor'],'number':item['number'],
                            'caption':b.caption,'section':s.code})
            entry['blocks'].append(item)
        entries.append(entry)
        if s.code!='F01':
            toc.append({'anchor':entry['anchor'],'title':s.title,'code':s.code,
                        'depth':entry['depth'],'heading':s.kind=='heading'})
        if s.code=='F04':
            toc.append({'anchor':'list-tables','title':'Daftar Tabel','code':'','depth':0,'heading':False})
    return {'entries':entries,'toc':toc,'tables':tables,'figures':figures,
            'required_count':sum(e['section'].required for e in entries),
            'reviewed_count':sum(e['section'].required and e['section'].reviewed and bool(e['section'].content.strip()) for e in entries)}
