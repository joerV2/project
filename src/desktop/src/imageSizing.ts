// Separate visual-model resolution from the lossless local OCR input.
export const MAX_VLM_PIXELS=2_000_000, MAX_VLM_EDGE=4096;
export const MAX_VLM_IMAGE_BYTES=2_200_000;
export const MAX_OCR_IMAGE_PIXELS=40_000_000, MAX_OCR_EDGE=16384;
export const MAX_OCR_BATCH_BYTES=48*1024*1024;
export function vlmSize(width:number,height:number):{width:number;height:number}{
 if(!Number.isInteger(width)||!Number.isInteger(height)||width<1||height<1)throw Error('Некорректное разрешение изображения');
 const long=Math.max(width,height),short=Math.min(width,height);
 // At least 1024 long edge and 768 short edge when the pixel budget permits it.
 const desired=Math.max(1,1024/long,768/short);
 const scale=Math.min(desired,Math.sqrt(MAX_VLM_PIXELS/(width*height)),MAX_VLM_EDGE/long);
 return {width:Math.max(1,Math.floor(width*scale)),height:Math.max(1,Math.floor(height*scale))};
}
