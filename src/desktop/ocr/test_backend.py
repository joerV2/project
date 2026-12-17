import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock
import worker

class BackendTests(unittest.TestCase):
    def run_with(self, providers, side_effect, force_cpu=False):
        ort=SimpleNamespace(get_available_providers=lambda:providers)
        with patch.dict(sys.modules, {'onnxruntime':ort}), patch.object(worker,'build_engine',side_effect=side_effect) as build:
            ocr=worker.engine(force_cpu)
            return ocr,build.call_args_list
    def test_gpu_available(self):
        gpu=Mock(return_value='gpu')
        ocr,calls=self.run_with(['DmlExecutionProvider','CPUExecutionProvider'],[gpu])
        self.assertEqual(ocr.backend,'DirectML'); self.assertEqual(ocr(None),'gpu'); self.assertEqual([x.args for x in calls],[(True,)])
    def test_no_gpu(self):
        ocr,calls=self.run_with(['CPUExecutionProvider'],[Mock()])
        self.assertEqual(ocr.backend,'CPU'); self.assertEqual([x.args for x in calls],[(False,)])
    def test_initialization_failure(self):
        ocr,calls=self.run_with(['DmlExecutionProvider'],[RuntimeError('driver'),Mock()])
        self.assertEqual(ocr.backend,'CPU'); self.assertEqual([x.args for x in calls],[(True,),(False,)])
    def test_inference_failure_retries_same_image(self):
        gpu=Mock(side_effect=RuntimeError('out of memory')); cpu=Mock(return_value='cpu')
        ort=SimpleNamespace(get_available_providers=lambda:['DmlExecutionProvider'])
        with patch.dict(sys.modules,{'onnxruntime':ort}),patch.object(worker,'build_engine',side_effect=[gpu,cpu]) as build:
            ocr=worker.engine(); image=object(); self.assertEqual(ocr(image),'cpu'); self.assertEqual(ocr(image),'cpu')
            gpu.assert_called_once_with(image); self.assertEqual(cpu.call_count,2); self.assertEqual(ocr.backend,'CPU'); self.assertEqual(build.call_count,2)
    def test_forced_cpu(self):
        ocr,calls=self.run_with(['DmlExecutionProvider'],[Mock()],True)
        self.assertEqual(ocr.backend,'CPU'); self.assertEqual([x.args for x in calls],[(False,)])
    def test_cpu_thread_bounds(self):
        for n,expected in [(1,1),(4,2),(16,8),(32,12),(None,1)]:
            with patch.object(worker.os,'cpu_count',return_value=n):
                self.assertEqual(worker.cpu_threads(),expected)
    def test_cpu_error_propagates(self):
        ocr,_=self.run_with(['CPUExecutionProvider'],[Mock(side_effect=ValueError('bad input'))])
        with self.assertRaises(ValueError):ocr(None)
