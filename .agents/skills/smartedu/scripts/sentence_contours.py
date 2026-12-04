"""Bind textbook text to visible frames or complete sentences using source PDF geometry."""
import math
import re
from copy import deepcopy
from extract_content import polygon_points, polygon_string
from readalong import document, paragraph
from region_conflicts import bounds, conflicts, inside, overlap_boxes

END = re.compile(r'[。！？!?]+[”’」』）】]*|…{2,}[”’」』）】]*')
ITEM = re.compile(r'^(?:[（(]\d+[)）]|\d+[.、]|[①-⑳]|[◎●])')


def polygon(area):
    values = list(map(int, area['polygon'].split(':')))
    return list(zip(values[::2], values[1::2]))


def rectangle(x, y, r, b):
    return [(x, y), (r, y), (r, b), (x, b)]


def normalized(text):
    return ''.join(text.split())


def words(area):
    body = area['edurich']['document']['body']
    if any(node['type'] != 'core:paragraph' for node in body):
        return []
    if any(c['type'] != 'core:text' for node in body for c in node['children']):
        return []
    return [''.join(c['value'] for c in node['children']) for node in body]


def compact(points):
    result = []
    for point in points:
        if not result or result[-1] != point:
            result.append(point)
    if result and result[-1] == result[0]:
        result.pop()
    changed = True
    while len(result) >= 3 and changed:
        changed = False
        for i, p in enumerate(result):
            a, b = result[i-1], result[(i+1) % len(result)]
            if (a[0]-p[0])*(b[1]-p[1]) == (a[1]-p[1])*(b[0]-p[0]):
                result.pop(i)
                changed = True
                break
    if sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(result,result[1:]+result[:1])) < 0:
        result.reverse()
    return result


def path_points(drawing, sx, sy):
    path = []
    for segment in drawing['items']:
        op, *p = segment
        if op == 're' and len(drawing['items']) == 1:
            path = rectangle(*p[0])
            break
        if op not in ('l', 'c') or (path and math.dist(path[-1],p[0]) > .1):
            return []
        if not path:
            path.append(p[0])
        if op == 'l':
            path.append(p[1])
        else:
            length = sum(math.dist(a,b) for a,b in zip(p,p[1:]))
            steps = max(3,min(40,math.ceil(length*max(sx,sy)/5)))
            for k in range(1,steps+1):
                t=k/steps
                path.append(tuple((1-t)**3*p[0][j]+3*t*(1-t)**2*p[1][j]+3*t*t*(1-t)*p[2][j]+t**3*p[3][j] for j in (0,1)))
    if not path:return []
    if len(drawing['items'])!=1 and not drawing['closePath'] and math.dist(path[0],path[-1])>1:return []
    return compact([(round(x*sx),round(y*sy)) for x,y in path])


def safe(points, others, width, height):
    try:
        polygon_points(polygon_string(points),width,height)
    except ValueError:
        return False
    box=bounds(points)
    near=[polygon(a) for a in others if overlap_boxes(box,bounds(polygon(a)))]
    return not any(0 in issue['regions'] for issue in conflicts([points]+near))


def framed(page, areas, width, height):
    sx,sy=width/page.rect.width,height/page.rect.height
    locked=set()
    candidates=[]
    for drawing in page.get_drawings():
        rect=drawing['rect']
        if not (10<rect.width<page.rect.width*.94 and 8<rect.height<page.rect.height*.32):continue
        if len(drawing['items'])>100 or max(drawing.get('fill_opacity') or 0,drawing.get('stroke_opacity') or 0)<.65:continue
        if drawing['fill'] is None and drawing['color'] is None:continue
        # Prefer a traced, continuous container to its shading/clip rectangle.
        curved=any(op[0]=='c' for op in drawing['items'])
        candidates.append((not curved,rect.get_area(),drawing))
    for _,_,drawing in sorted(candidates,key=lambda v:v[:2]):
        rect=drawing['rect']
        x,y,r,b=rect.x0*sx,rect.y0*sy,rect.x1*sx,rect.y1*sy
        members=[]
        for a in areas:
            l,t,rr,bb=bounds(polygon(a))
            if x-1<=l and rr<=r+1 and y-1<=t and bb<=b+1:
                members.append(a)
        if not members or any(id(a) in locked or a['edurich']['assets'] for a in members):continue
        if any(not words(a) and not any(v['type']=='math:block' for v in a['edurich']['document']['body']) for a in members):continue
        boxes=[bounds(polygon(a)) for a in members]
        l=min(v[0] for v in boxes);t=min(v[1] for v in boxes);rr=max(v[2] for v in boxes);bb=max(v[3] for v in boxes)
        if (rr-l)*(bb-t)<.18*(r-x)*(b-y) or (b-y)>4.3*(bb-t):continue
        # Separate columns and independently numbered items remain independent.
        ordered=sorted(boxes,key=lambda v:v[0])
        if any(v[0]-u[2] > max(18*sx,(r-x)*.18) for u,v in zip(ordered,ordered[1:])):continue
        if sum(bool(ITEM.match(''.join(words(a)))) for a in members)>1:continue
        pts=path_points(drawing,sx,sy)
        if len(pts)<3:continue
        if not all(inside(((q[0]+q[2])/2,(q[1]+q[3])/2),pts) for q in boxes):continue
        ids={id(a) for a in members};others=[a for a in areas if id(a) not in ids]
        if not safe(pts,others,width,height):continue
        first=members[0];merged=deepcopy(first);merged['polygon']=polygon_string(pts)
        if len(members)>1:
            if not all(len(words(a))==1 for a in members):continue
            lines=sorted(members,key=lambda a:(round(bounds(polygon(a))[1]/10),bounds(polygon(a))[0]))
            text=''.join(words(a)[0].strip() for a in lines)
            merged['edurich']['document']['body']=[paragraph('text',text)]
        at=areas.index(first);areas[at]=merged
        areas[:]=[a for a in areas if id(a) not in ids]
        locked.add(id(merged))
    return locked


def raw_lines(page,sx,sy):
    rows={};body_chars=[];ruby_tokens=[]
    for block in page.get_text('rawdict',flags=0)['blocks']:
        for line in block['lines']:
            for span in line['spans']:
                raw=span['chars']
                if 'Hanyu' in span['font']:
                    value=''.join(c['c'] for c in raw)
                    for m in re.finditer(r'\S+',value):
                        cs=raw[m.start():m.end()]
                        ruby_tokens.append(((cs[0]['bbox'][0]+cs[-1]['bbox'][2])*sx/2, sum(cs[0]['bbox'][1::2])*sy/2))
                else:
                    for c in raw:
                        if c['c'].strip():
                            x,y,r,b=c['bbox'];body_chars.append((c['c'],(round(x*sx),round(y*sy),round(r*sx),round(b*sy))))
            chars=[c for s in line['spans'] if 'Hanyu' not in s['font'] for c in s['chars'] if c['c'].strip()]
            if not chars:continue
            key=''.join(c['c'] for c in chars)
            boxes=[(round(c['bbox'][0]*sx),round(c['bbox'][1]*sy),round(c['bbox'][2]*sx),round(c['bbox'][3]*sy)) for c in chars]
            rows.setdefault(key,[]).append(boxes)
    return rows,body_chars,ruby_tokens


def stepped(boxes):
    """Adjacent line bands meet halfway through the interline space."""
    right=[];left=[]
    for i,(x,y,r,b) in enumerate(boxes):
        top=y if i==0 else (boxes[i-1][3]+y)//2
        bottom=b if i==len(boxes)-1 else (b+boxes[i+1][1])//2
        right.extend([(r,top),(r,bottom)])
        left.extend([(x,top),(x,bottom)])
    return compact(right+left[::-1])


def refine(page,data):
    width,height=data['width'],data['height']
    areas=list(data['areas']);locked=framed(page,areas,width,height)
    sx,sy=width/page.rect.width,height/page.rect.height
    lookup,body_chars,ruby_tokens=raw_lines(page,sx,sy);records=[]
    for i,a in enumerate(areas):
        vals=words(a);box=bounds(polygon(a))
        if id(a) in locked or not vals or len(vals)>2 or (len(vals)==2 and re.search('[一-龥]',vals[0])):continue
        text=normalized(vals[-1])
        if re.search(r'[A-Za-z]\s+[A-Za-z]',vals[-1]):continue
        if len(text)<2 or not re.search('[一-龥]',text):continue
        choices=lookup.get(text,[])
        glyphs=min(choices,key=lambda g:abs(g[0][0]-box[0])+abs(g[0][1]-box[1])) if choices else None
        if glyphs and abs(glyphs[0][1]-box[1])>box[3]-box[1]+3: glyphs=None
        if glyphs is None:
            x,y,r,b=box
            candidates=sorted(((t,q) for t,q in body_chars if x<=(q[0]+q[2])/2<=r and y<=(q[1]+q[3])/2<=b),key=lambda c:c[1][0])
            if ''.join(t for t,q in candidates)==text:glyphs=[q for t,q in candidates]
        reading=None
        if len(vals)==2 and glyphs and len(glyphs)==len(text):
            x,y,r,b=box
            centers=sorted(rx for rx,ry in ruby_tokens if x<=rx<=r and y<=ry<=b)
            syllables=vals[0].split()
            if len(centers)==len(syllables):
                reading=[[] for c in text]
                for rx,syllable in zip(centers,syllables):
                    idx=min(range(len(glyphs)),key=lambda k:abs(rx-(glyphs[k][0]+glyphs[k][2])/2))
                    reading[idx].append(syllable)
        records.append((i,text,box,glyphs,vals[:-1],reading))
    chains=[]
    for row in records:
        i,text,box,glyphs,ruby,reading=row
        if chains:
            j,prev,old,_,_,_=chains[-1][-1];h=old[3]-old[1]
            adjacent=(i==j+1 and -.08*h<=box[1]-old[3]<=1.35*h and abs((box[3]-box[1])-h)<h*.45
                      and old[2]>box[0]+h and abs(old[0]-box[0])<max(3*h,30*sx))
            if adjacent and len(prev)>=5 and old[2]>=box[2]-1.3*h and not END.search(prev[-1:]) and not ITEM.match(text) and not prev.endswith(('：',':','”','」','……')) and (re.search('[，、；：。！？]',prev+text) or len(prev)>=9):
                chains[-1].append(row);continue
        chains.append([row])
    replacements={};removed=set();count=0;groups=0
    for chain in chains:
        if len(chain)==1 and not END.search(chain[0][1].rstrip('。！？!?…”’」』）】')):continue
        if not END.search(''.join(row[1] for row in chain)) and not chain[-1][1].endswith('……'):continue
        oldids={i for i,*_ in chain}
        others=[a for i,a in enumerate(areas) if i not in oldids and i not in removed]
        others.extend(a for v in replacements.values() for a in v)
        sentences=[];pieces=[];bad=False
        for i,text,box,glyphs,ruby,reading in chain:
            ends=[m.end() for m in END.finditer(text)]
            if ends and (len(ends)>1 or ends[-1]!=len(text)) and (not glyphs or (ruby and reading is None)):
                # Ruby is retained as a unit until its individual glyph alignment is known.
                ends=[len(text)] if END.search(text[-1:]) else []
            offsets=[0]+ends+([] if ends and ends[-1]==len(text) else [len(text)])
            for start,end in zip(offsets,offsets[1:]):
                if start==end:continue
                x,y,r,b=box
                if start or end<len(text):
                    if not glyphs or len(glyphs)!=len(text):bad=True;break
                    if start:x=max(x,(glyphs[start-1][2]+glyphs[start][0])//2+1)
                    if end<len(text):r=min(r,(glyphs[end-1][2]+glyphs[end][0])//2-1)
                segment_ruby=ruby
                if reading is not None and (start or end<len(text)):
                    segment_ruby=[' '.join(t for syllables in reading[start:end] for t in syllables)]
                pieces.append((text[start:end],(x,y,r,b),segment_ruby))
                if end in ends:sentences.append(pieces);pieces=[]
        if pieces:sentences.append(pieces)
        if bad or not sentences:continue
        fresh=[]
        for n,sentence in enumerate(sentences):
            text=''.join(s[0] for s in sentence)
            doc=document(f'sentence-{chain[0][0]}-{n}','zh')
            pronunciation=' '.join(p for s in sentence for p in s[2])
            doc['document']['body']=([paragraph('reading',pronunciation)] if pronunciation else [])+[paragraph('text',text)]
            boxes=[s[1] for s in sentence];parts=[]
            for q in boxes:
                if parts and min(parts[-1][-1][2],q[2])-max(parts[-1][-1][0],q[0])>2 and parts[-1][-1][3]<q[1]:parts[-1].append(q)
                else:parts.append([q])
            for part in parts:
                pts=stepped(part)
                if not safe(pts,others+fresh,width,height):
                    candidates=[rectangle(*q) for q in part]
                else:candidates=[pts]
                for pts in candidates:
                    if not safe(pts,others+fresh,width,height):bad=True;break
                    fresh.append(dict(polygon=polygon_string(pts),edurich=doc))
        if bad:continue
        removed.update(oldids);replacements[chain[0][0]]=fresh
        count+=len(chain);groups+=len(sentences)
    out=[]
    for i,a in enumerate(areas):
        if i in replacements:out.extend(replacements[i])
        elif i not in removed:out.append(a)
    return dict(data,areas=out),dict(frames=len(locked),source_lines=count,sentences=groups)
