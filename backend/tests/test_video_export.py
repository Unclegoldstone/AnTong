import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import imageio_ffmpeg
import numpy as np
from fastapi.testclient import TestClient
from pydantic import ValidationError

from common.schemas import Annotation, IncrementOutput, Metric, TaskRequest, VideoDisplaySettings, VideoExportRequest
from runtime.manager import TaskManager
from runtime.services import IncrementService, ServiceRegistry
from runtime.video_export import AnnotationRenderer, VideoExporter, output_name
from main import app


class FakeModel:
    def create_session(self, config):
        return {'frames':0,'threshold':config.threshold,'closed':False}

    def infer(self, frame, *, session, task_id, camera_id, frame_id, timestamp_ms, **kwargs):
        session['frames'] += 1
        return IncrementOutput(task_id=task_id,camera_id=camera_id,increment_id='test_export',frame_id=frame_id,
            timestamp_ms=timestamp_ms,statistics=[Metric(key='count',name='数量',value=session['frames'])],
            annotations=[Annotation(id='test',class_name='fire',label='明火 · 已告警',confidence=.9,level='warning',coordinates=(.1,.1,.7,.7))])

    def finish_session(self, session, timestamp, reason):
        session['closed']=True
        return {}


def fixture(root, audio=False):
    services=ServiceRegistry()
    services.register(IncrementService({'id':'test_export'},FakeModel))
    manager=TaskManager(root/'data',services)
    source_id='b'*32
    folder=manager.data/'videos'/source_id; folder.mkdir()
    source=folder/('source.mp4' if audio else 'source.avi')
    if audio:
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error','-y',
            '-f','lavfi','-i','color=c=white:size=160x120:rate=5','-f','lavfi','-i','sine=frequency=1000:sample_rate=44100',
            '-t','0.6','-c:v','libx264','-c:a','aac',str(source)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    else:
        writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'MJPG'),5,(160,120))
        assert writer.isOpened()
        for _ in range(3): writer.write(np.full((120,160,3),255,np.uint8))
        writer.release()
    metadata=dict(name='导出测试.mp4',stored_name=source.name,fps=5,frames=3,duration_s=.6,width=160,height=120)
    (folder/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False),encoding='utf-8')
    request=VideoExportRequest(source_id=source_id,settings={'incrementId':'test_export','threshold':.42},
        display={'lineWidth':3,'labels':False})
    return manager,request


def wait_job(exporter,key):
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        job=exporter.get(key)
        if job['status'] not in {'queued','running','finalizing'}: return job
        time.sleep(.02)
    raise AssertionError('Export timed out')


class ExportTests(unittest.TestCase):
    def test_real_encoded_video_snapshot_and_preview_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,request=fixture(root)
            preview=manager.create(TaskRequest(source_id=request.source_id,settings=request.settings))
            manager.next_frame(preview)
            exporter=VideoExporter(manager,root/'outputs')
            job=exporter.start(request)
            request.settings.threshold=.9; request.display.boxes=False
            done=wait_job(exporter,job['id'])
            self.assertEqual(done['status'],'completed',done)
            self.assertEqual(done['processed_frames'],3)
            self.assertEqual(done['file_name'],'导出测试.mp4')
            self.assertEqual(preview.frames,1)
            self.assertEqual(preview.sessions['test_export']['frames'],1)
            exported=exporter.jobs[job['id']]
            self.assertEqual(exported.task.request.settings.threshold,.42)
            self.assertTrue(exported.request.display.boxes)
            self.assertIs(manager.registry.get('test_export').model(),manager.registry.get('test_export').model())
            cap=cv2.VideoCapture(done['output_path'])
            self.assertTrue(cap.isOpened())
            self.assertEqual(cap.get(cv2.CAP_PROP_FRAME_COUNT),3)
            self.assertAlmostEqual(cap.get(cv2.CAP_PROP_FPS),5,places=1)
            ok,frame=cap.read(); cap.release()
            self.assertTrue(ok)
            self.assertLess(int(frame[12,16,0]),150) # 红框被实际编码进视频。
            self.assertEqual(list((root/'outputs').glob('*.part*')),[])
            manifest=json.loads((manager.data/'results'/done['task_id']/'export.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['settings']['settings']['threshold'],.42)
            manager.finish(preview,'stopped')

    def test_audio_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,request=fixture(root,audio=True)
            exporter=VideoExporter(manager,root/'outputs')
            done=wait_job(exporter,exporter.start(request)['id'])
            self.assertEqual(done['status'],'completed',done)
            audio=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error',
                '-i',done['output_path'],'-map','0:a:0','-f','null','-'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            self.assertEqual(audio.returncode,0,audio.stderr)

    def test_failure_keeps_existing_file_and_cleans_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,request=fixture(root)
            exporter=VideoExporter(manager,root/'outputs'); exporter.output_root.mkdir()
            target=exporter.output_root/'导出测试.mp4'; target.write_bytes(b'previous result')
            with patch('runtime.video_export.AnnotationRenderer.render',side_effect=RuntimeError('render failed')):
                done=wait_job(exporter,exporter.start(request)['id'])
            self.assertEqual(done['status'],'error')
            self.assertEqual(target.read_bytes(),b'previous result')
            self.assertEqual([p.name for p in exporter.output_root.iterdir()],['导出测试.mp4'])

    def test_display_switches_line_width_and_chinese_labels(self):
        frame=np.full((120,160,3),255,np.uint8)
        model=FakeModel()
        output=model.infer(frame,session={'frames':0},task_id='a',camera_id='b',frame_id=0,timestamp_ms=0)
        renderer=AnnotationRenderer(VideoDisplaySettings(labels=False,boxes=False))
        np.testing.assert_array_equal(renderer.render(frame,[output]),frame)
        renderer=AnnotationRenderer(VideoDisplaySettings(labels=False,lineWidth=4))
        drawn=renderer.render(frame,[output])
        self.assertFalse(np.array_equal(drawn[12:16,16],frame[12:16,16]))
        renderer=AnnotationRenderer(VideoDisplaySettings(classes={'fire':{'labels':False,'boxes':False}}))
        np.testing.assert_array_equal(renderer.render(frame,[output]),frame)
        renderer=AnnotationRenderer(VideoDisplaySettings(),overlay=False)
        np.testing.assert_array_equal(renderer.render(frame,[output]),frame)
        renderer=AnnotationRenderer(VideoDisplaySettings(boxes=False))
        self.assertFalse(np.array_equal(renderer.render(frame,[output]),frame))

    def test_paths_and_request_validation(self):
        self.assertEqual(output_name('../../video.mp4'),'video.mp4')
        self.assertEqual(output_name(r'C:\fakepath\测试.mp4'),'测试.mp4')
        self.assertEqual(output_name('CON.mp4'),'_CON.mp4')
        for update in [{'source_type':'camera'},{'loop':True},{'start_position_ms':500},{'display':{'lineWidth':float('nan')}}]:
            with self.assertRaises(ValidationError):
                VideoExportRequest(source_id='a'*32,settings={'incrementId':'test_export'},**update)

    def test_supported_output_containers_keep_original_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,request=fixture(root)
            exporter=VideoExporter(manager,root/'outputs')
            metadata_path=manager.data/'videos'/request.source_id/'metadata.json'
            for extension in ['.mp4','.mov','.m4v','.avi','.mkv','.webm','.ogg','.ogv']:
                with self.subTest(extension=extension):
                    metadata=json.loads(metadata_path.read_text(encoding='utf-8'))
                    metadata['name']='格式测试'+extension
                    metadata_path.write_text(json.dumps(metadata,ensure_ascii=False),encoding='utf-8')
                    done=wait_job(exporter,exporter.start(request)['id'])
                    self.assertEqual(done['status'],'completed',done)
                    self.assertEqual(Path(done['output_path']).suffix,extension)
                    cap=cv2.VideoCapture(done['output_path'])
                    frames=0
                    while cap.read()[0]: frames+=1
                    cap.release()
                    self.assertEqual(frames,3)

    def test_api_export_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); manager,request=fixture(root)
            exporter=VideoExporter(manager,root/'outputs')
            with patch('api.routes.exporter',exporter),TestClient(app) as client:
                response=client.post('/api/v1/exports',json=request.model_dump(mode='json'))
                self.assertEqual(response.status_code,200,response.text)
                key=response.json()['id']
                done=wait_job(exporter,key)
                self.assertEqual(client.get('/api/v1/exports/'+key).json()['status'],'completed',done)
                self.assertEqual(client.get('/api/v1/exports/missing').status_code,404)


if __name__=='__main__': unittest.main()
