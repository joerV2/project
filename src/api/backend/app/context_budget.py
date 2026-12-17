"""Conservative context planning, independent of subscription accounting."""
import math, json, re
MAX_IMAGES=5
MAX_OUTPUT=32768
IMAGE_TOKENS=2048

def estimate(text):
    # Mixed-language estimate: code points / 3, UTF-8 bytes / 5 and lexical floor. Not a tokenizer.
    return max(math.ceil(len(text)/3),math.ceil(len(text.encode('utf-8',errors='replace'))/5),len(re.findall(r'[^\W_]+|[^\s\w]|_',text)))

def overhead(prompt,schema):
    return estimate(prompt)+estimate(json.dumps(schema,ensure_ascii=False,separators=(',',':')))+128

def input_budget(body,system,schema):
    material=estimate(body.text)+estimate(body.ocr_text)+IMAGE_TOKENS*len(body.images)
    history=sum(estimate(t.user)+estimate(t.assistant)+32 for t in body.history)
    return material+history+overhead(system,schema)+128

def safety(ctx): return max(512,min(2048,math.ceil(ctx*.0625)))

def output_limit(ctx,input_tokens): return min(MAX_OUTPUT,ctx-input_tokens-safety(ctx))

def context_error(): return 'Недостаточно контекста модели (context_length_exceeded)'
