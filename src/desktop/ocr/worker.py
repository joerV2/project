"""Local OCR; input/output over stdin/stdout only. No user images written to disk."""
import base64, json, sys, contextlib, io, math, os, gc, time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MAX_BYTES=35*1024*1024
MAX_BATCH_BYTES=48*1024*1024
MAX_PIXELS=40_000_000
MAX_EDGE=16384


def build_engine(use_dml=False):
    # RapidOCR 3.9.2 does not set the session options required by DirectML.
    # Configure the pinned backend before it constructs its three sessions.
    import onnxruntime as ort
    from rapidocr.inference_engine.onnxruntime.main import OrtInferSession
    from rapidocr.inference_engine.onnxruntime.provider_config import ProviderConfig
    original_dml_cfg = ProviderConfig.dml_ep_cfg
    def dml_cfg(self):
        return dict(original_dml_cfg(self))
    original_options = OrtInferSession._init_sess_opts
    original_init = OrtInferSession.__init__
    def options(cfg):
        opts = original_options(cfg)
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        if use_dml:
            opts.enable_mem_pattern = False
        else:
            # Keep full-resolution inference; reuse CPU allocations across pages.
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.enable_mem_pattern = True
            opts.enable_cpu_mem_arena = True
            # Three sessions are used sequentially; idle pools should not spin.
            opts.add_session_config_entry('session.intra_op.allow_spinning', '0')
            opts.add_session_config_entry('session.inter_op.allow_spinning', '0')
        return opts
    def init(session, cfg):
        original_init(session, cfg)
        providers = session.session.get_providers()
        if use_dml and (not providers or providers[0] != 'DmlExecutionProvider'):
            raise RuntimeError('DirectML session fell back to CPU')
        if use_dml:
            # Surface runtime failures so the whole image can be retried on CPU.
            session.session.disable_fallback()
    ProviderConfig.dml_ep_cfg = dml_cfg
    OrtInferSession._init_sess_opts = staticmethod(options)
    OrtInferSession.__init__ = init
    try:
        return _rapid_engine(use_dml)
    finally:
        ProviderConfig.dml_ep_cfg = original_dml_cfg
        OrtInferSession._init_sess_opts = staticmethod(original_options)
        OrtInferSession.__init__ = original_init


def cpu_threads():
    # Allow larger CPUs to use more cores while bounding memory/thread contention.
    return min(12, max(1, (os.cpu_count() or 2)//2))


def _rapid_engine(use_dml):
    import cv2
    # Avoid OpenCV spawning another large thread pool beside ONNX Runtime.
    cv2.setNumThreads(1 if use_dml else min(4, cpu_threads()))
    from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR
    return RapidOCR(params={
        'EngineConfig.onnxruntime.use_dml':use_dml,
        'EngineConfig.onnxruntime.dml_ep_cfg':{'device_id':0},
        'EngineConfig.onnxruntime.intra_op_num_threads': cpu_threads() if not use_dml else 1,
        'EngineConfig.onnxruntime.inter_op_num_threads':1,
        'Global.text_score':0.25, 'Global.max_side_len':4096,
        'Det.limit_type':'max', 'Det.limit_side_len':4096,
        'Det.engine_type':EngineType.ONNXRUNTIME,'Det.lang_type':LangDet.CH,'Det.model_type':ModelType.SERVER,'Det.ocr_version':OCRVersion.PPOCRV5,'Det.model_path':str(ROOT/'models/det.onnx'),
        'Cls.engine_type':EngineType.ONNXRUNTIME,'Cls.ocr_version':OCRVersion.PPOCRV4,'Cls.model_path':str(ROOT/'models/cls.onnx'),
        'Rec.engine_type':EngineType.ONNXRUNTIME,'Rec.lang_type':LangRec.CYRILLIC,'Rec.model_type':ModelType.MOBILE,'Rec.ocr_version':OCRVersion.PPOCRV5,'Rec.model_path':str(ROOT/'models/rec.onnx'),
    })


class AutoOCR:
    def __init__(self, force_cpu=False):
        import onnxruntime as ort
        self.impl = None
        self.backend = 'CPU'
        if not force_cpu and 'DmlExecutionProvider' in ort.get_available_providers():
            try:
                self.impl = build_engine(True)
                self.backend = 'DirectML'
            except Exception as exc:
                print('[OCR] DirectML initialization failed: '+str(exc)[:300], file=sys.stderr)
        if self.impl is None:
            gc.collect()
            self.impl = build_engine(False)
        print('[OCR] Backend: '+self.backend, file=sys.stderr, flush=True)
        if self.backend == 'CPU':
            print(f'[OCR] CPU threads: {cpu_threads()}', file=sys.stderr, flush=True)

    def __call__(self, image):
        try:
            return self.impl(image)
        except Exception as exc:
            if self.backend != 'DirectML':
                raise
            print('[OCR] DirectML inference failed: '+str(exc)[:300], file=sys.stderr)
        # Outside the exception scope to release GPU session references.
        self.impl = None
        gc.collect()
        self.impl = build_engine(False)
        self.backend = 'CPU'
        print('[OCR] Backend: CPU (fallback)', file=sys.stderr, flush=True)
        print(f'[OCR] CPU threads: {cpu_threads()}', file=sys.stderr, flush=True)
        return self.impl(image)


def engine(force_cpu=False):
    return AutoOCR(force_cpu)

def ocr_size(w, h):
    # Never reduce an original. Enlarge small images only, with a bound on
    # extreme aspect ratios and unnecessary memory use.
    if max(w,h)>=1200 and min(w,h)>=768:
        return w,h
    desired=max(1,1200/max(w,h),768/min(w,h))
    scale=max(1,min(desired,math.sqrt(4_000_000/(w*h)),4096/max(w,h)))
    return max(w,round(w*scale)),max(h,round(h*scale))

def decode_image(value):
    import numpy as np
    from PIL import Image, ImageOps
    head, sep, body=value.partition(',')
    if head not in ('data:image/jpeg;base64','data:image/png;base64','data:image/webp;base64') or not sep: raise ValueError('Некорректное изображение')
    data=base64.b64decode(body,validate=True)
    if len(data)>MAX_BYTES: raise ValueError('Изображение слишком большое')
    with Image.open(io.BytesIO(data)) as original:
        if original.format not in ('JPEG','PNG','WEBP') or original.width*original.height>MAX_PIXELS or max(original.size)>MAX_EDGE: raise ValueError('Некорректное разрешение')
        img=ImageOps.exif_transpose(original)
        if 'A' in img.getbands() or 'transparency' in img.info:
            rgba=img.convert('RGBA'); background=Image.new('RGBA',rgba.size,'white'); background.alpha_composite(rgba); img=background.convert('RGB')
        else: img=img.convert('RGB')
        size=ocr_size(*img.size)
        if size!=img.size: img=img.resize(size,Image.Resampling.LANCZOS)
        return np.asarray(img)[:,:,::-1].copy()

def axis_tiles(length, core_max=2560, margin=256):
    # Evenly sized cores with overlapping margins; every pixel belongs to a core.
    n=max(1,math.ceil(length/core_max))
    return [(max(0,a-margin),min(length,b+margin),a,b)
            for i in range(n) for a,b in [(i*length//n,(i+1)*length//n)]]

def lines(result):
    texts=result.txts if result.txts is not None else []
    scores=result.scores if result.scores is not None else []
    return [(''+str(t),float(scores[i]) if i<len(scores) else 1.) for i,t in enumerate(texts)]

def format_lines(items):
    return '\n'.join(('[неуверенно] ' if score<.65 else '')+text for text,score in items)

def tiled_lines(ocr,img):
    import numpy as np
    h,w=img.shape[:2]; rows=[]
    # Do not shrink large photos. Run overlapping native-resolution tiles only
    # when the full frame would be too costly for the detector.
    for y0,y1,cy0,cy1 in axis_tiles(h):
        for x0,x1,cx0,cx1 in axis_tiles(w):
            result=ocr(np.ascontiguousarray(img[y0:y1,x0:x1])); items=lines(result)
            boxes=getattr(result,'boxes',None)
            if boxes is None or len(boxes)!=len(items):
                if items: raise ValueError('OCR не вернул координаты строк для большого изображения')
                continue
            for box,(text,score) in zip(boxes,items):
                points=np.asarray(box).reshape(-1,2)
                l,r=float(points[:,0].min())+x0,float(points[:,0].max())+x0
                t,b=float(points[:,1].min())+y0,float(points[:,1].max())+y0
                cx,cy=(l+r)/2,(t+b)/2
                # The overlap gives the detector context without double-counting
                # identical lines. A long line crossing tiles may remain fragments.
                if not (cx0<=cx<cx1 and cy0<=cy<cy1): continue
                rows.append((l,t,r,b,text,score))
    rows.sort(key=lambda q:((q[1]+q[3])/2,q[0]))
    # Cluster near-horizontal lines before sorting by x within each row.
    bands=[]
    for row in rows:
        cy=(row[1]+row[3])/2; height=max(1,row[3]-row[1])
        if bands and abs(cy-bands[-1][0])<=min(height,bands[-1][1])*.5:
            bands[-1][2].append(row)
        else: bands.append((cy,height,[row]))
    return [(r[4],r[5]) for _,_,band in bands for r in sorted(band,key=lambda q:q[0])]

def recognize(ocr, value):
    img=decode_image(value); h,w=img.shape[:2]
    if max(w,h)>4096 or w*h>10_000_000:
        return format_lines(tiled_lines(ocr,img))
    return format_lines(lines(ocr(img)))

def check_sample(texts):
    """Smoke test checks basic bilingual recognition, not exact transcription."""
    recognized=' '.join(texts).casefold()
    if not all(token in recognized for token in ('текст','123','english','456')):
        raise RuntimeError('OCR smoke test: Russian/English sample was not recognized: '+recognized)
    if 'русский текст 123' not in recognized or 'english text 456' not in recognized:
        print('WARNING: OCR runs, but sample transcription is imperfect: '+recognized, file=sys.stderr)
    return {'ok':True,'text':list(texts)}

def main():
    # Libraries may log to stdout; preserve the protocol stream separately.
    out=sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        is_check='--check' in sys.argv
        if not is_check:
            raw=sys.stdin.buffer.read(MAX_BATCH_BYTES+1024)
            images=json.loads(raw)
            if not isinstance(images,list) or not 1<=len(images)<=5 or any(not isinstance(x,str) for x in images) or sum(len(x) for x in images)>MAX_BATCH_BYTES:raise ValueError('Недопустимый пакет OCR')
        ocr=engine(force_cpu="--cpu" in sys.argv)
        if is_check:
            from PIL import Image,ImageDraw,ImageFont
            import numpy as np, os
            font=ImageFont.truetype(str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/arial.ttf'),34)
            img=Image.new('RGB',(640,160),'white');draw=ImageDraw.Draw(img)
            draw.text((20,18),'Русский текст 123',font=font,fill='black')
            draw.text((20,78),'English text 456',font=font,fill='black')
            result=ocr(np.asarray(img)[:,:,::-1].copy())
            value=check_sample(result.txts or ())
            value['backend']=ocr.backend
        else:
            value=[]
            for i,image in enumerate(images):
                start=time.monotonic()
                value.append(recognize(ocr,image))
                print(f'[OCR] Image {i+1}/{len(images)}: {ocr.backend}, {time.monotonic()-start:.2f}s',file=sys.stderr,flush=True)
    out.write(json.dumps(value,ensure_ascii=True));out.flush()
if __name__=='__main__':
    try:main()
    except Exception as e:
        print(type(e).__name__+': '+str(e)[:300],file=sys.stderr);sys.exit(1)
