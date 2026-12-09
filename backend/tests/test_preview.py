import unittest
from unittest.mock import patch
import cv2
import numpy as np
from fastapi.testclient import TestClient
from main import app

class PreviewCamera:
    instances=[]
    def __init__(self,url):
        self.closed=False
        self.instances.append(self)
    def read(self,stop):
        return np.zeros((1440,2560,3),np.uint8)
    def release(self):
        self.closed=True

class PreviewTests(unittest.TestCase):
    def test_binary_and_legacy_preview(self):
        with patch('runtime.network_camera.NetworkCamera',PreviewCamera),TestClient(app) as client:
            for binary in (True,False):
                with client.websocket_connect('/api/v1/camera-preview') as ws:
                    ws.send_json(dict(url='https://example.com/test.flv',binary=binary))
                    for i in range(2):
                        if binary:
                            frame=cv2.imdecode(np.frombuffer(ws.receive_bytes(),np.uint8),1)
                            self.assertEqual(frame.shape[:2],(720,1280))
                        else:
                            packet=ws.receive_json()
                            self.assertEqual(packet['type'],'preview')
                            self.assertEqual(packet['width'],2560)
                        ws.send_json(dict(type='ack' if i==0 else 'stop'))
                self.assertTrue(PreviewCamera.instances[-1].closed)
