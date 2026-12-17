"""Usage: embedded python.exe benchmark.py folder. Each image may have a same-name .txt reference."""
import sys,base64,re,time
from pathlib import Path
from worker import engine,recognize

def norm(t):return re.sub(r'\s+',' ',t.casefold()).strip()
def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

def main():
    ocr=engine(force_cpu="--cpu" in sys.argv);folder=Path(sys.argv[1]);total=errors=0;elapsed=0;count=0
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in ('.png','.jpg','.jpeg','.webp'):continue
        mime={'.png':'png','.jpg':'jpeg','.jpeg':'jpeg','.webp':'webp'}[p.suffix.lower()]
        value='data:image/'+mime+';base64,'+base64.b64encode(p.read_bytes()).decode('ascii')
        start=time.monotonic();text=recognize(ocr,value);seconds=time.monotonic()-start;elapsed+=seconds;count+=1
        print(f'\n{p.name} | {ocr.backend} | {seconds:.2f}s\n{text}')
        ref=p.with_suffix('.txt')
        if ref.is_file():
            a=norm(ref.read_text(encoding='utf-8-sig'));b=norm(text.replace('[неуверенно] ',''));d=distance(a,b);total+=len(a);errors+=d
            print(f'CER: {d/max(1,len(a)):.1%}')
    if count:print(f'Images: {count}; total: {elapsed:.2f}s; mean: {elapsed/count:.2f}s')
    if total:print(f'Overall CER: {errors/total:.1%}')
if __name__=='__main__':main()
