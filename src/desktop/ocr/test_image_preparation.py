import base64, io, unittest
from types import SimpleNamespace
from PIL import Image
import numpy as np
import worker

class ImagePreparationTests(unittest.TestCase):
    def uri(self, w,h,mode='RGB'):
        image=Image.new(mode,(w,h),(12,34,56) if mode=='RGB' else (12,34,56,0));out=io.BytesIO();image.save(out,format='PNG');return 'data:image/png;base64,'+base64.b64encode(out.getvalue()).decode()
    def test_large_photo_keeps_pixels(self):
        image=worker.decode_image(self.uri(4000,3000))
        self.assertEqual(image.shape,(3000,4000,3));self.assertEqual(image[0,0].tolist(),[56,34,12])
    def test_small_photo_enlarged(self):
        image=worker.decode_image(self.uri(320,240))
        self.assertEqual(image.shape,(900,1200,3))
    def test_alpha_white(self):
        image=worker.decode_image(self.uri(320,240,'RGBA'))
        self.assertEqual(image[0,0].tolist(),[255,255,255])
    def test_limit_no_shrink(self):
        self.assertEqual(worker.ocr_size(5000,4000),(5000,4000));self.assertEqual(worker.ocr_size(9000,200),(9000,200))
    def test_tiles_cover_full_resolution(self):
        for length in (2560,2561,4000,16000):
            spans=worker.axis_tiles(length); self.assertEqual(spans[0][2],0);self.assertEqual(spans[-1][3],length)
            self.assertTrue(all(b-a<=3072 and a<=c<d<=b for a,b,c,d in spans))
            self.assertTrue(all(x[3]==y[2] for x,y in zip(spans,spans[1:])))
    def test_tile_overlap_single_line(self):
        # Fake detector reads a marker at x=2500, y=100 in both overlapping tiles.
        img=np.zeros((1000,5000,3),dtype=np.uint8);img[100,2500,0]=255
        def fake(tile):
            ys,xs=np.where(tile[:,:,0]==255)
            if not len(xs):return SimpleNamespace(txts=None,scores=None,boxes=None)
            x,y=int(xs[0]),int(ys[0]);return SimpleNamespace(txts=['line'],scores=[.9],boxes=[[[x-5,y-5],[x+5,y-5],[x+5,y+5],[x-5,y+5]]])
        self.assertEqual(worker.tiled_lines(fake,img),[('line',.9)])
    def test_uncertain_line_preserved(self):
        self.assertEqual(worker.format_lines([('one',.5),('two',.9)]),'[неуверенно] one\ntwo')
    def test_bad_image(self):
        with self.assertRaises(Exception):worker.decode_image('data:image/png;base64,abc')
if __name__=='__main__':unittest.main()
