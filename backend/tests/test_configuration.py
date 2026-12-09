import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from fastapi import HTTPException
from runtime.configuration import ConfigurationStore
from runtime.manager import TaskManager
from api.configuration import GlobalSettings, InputsConfiguration, save_settings, save_inputs, inputs


class ConfigurationTests(unittest.TestCase):
    def test_json_write_failure_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigurationStore(tmp)
            store.write('settings.json', {'evidence_directory':'original'})
            with patch('runtime.configuration.os.replace', side_effect=OSError):
                with self.assertRaises(OSError):
                    store.write('settings.json', {'evidence_directory':'broken'})
            self.assertEqual(store.read('settings.json', {})['evidence_directory'], 'original')
            self.assertFalse(list(Path(tmp).glob('*.tmp')))

    def test_directory_change_restart_and_running_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = TaskManager(root/'data', ocr=Mock())
            old = manager.evidence.root
            target = root/'new-evidence'
            with patch('api.configuration.manager', manager):
                with self.assertRaises(HTTPException):
                    save_settings(GlobalSettings(evidence_directory='relative'))
                save_settings(GlobalSettings(evidence_directory=str(target)))
                self.assertEqual(manager.evidence.root, target.resolve())
                self.assertTrue(old.is_dir())
                restarted = TaskManager(root/'data', ocr=Mock())
                self.assertEqual(restarted.evidence.root, target.resolve())
                manager.tasks['active'] = Mock(status='running')
                with self.assertRaises(HTTPException) as error:
                    save_settings(GlobalSettings(evidence_directory=str(root/'blocked')))
                self.assertEqual(error.exception.status_code, 409)

    def test_inputs_roundtrip_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = TaskManager(Path(tmp), ocr=Mock())
            source = {'id':'cam1','name':'大门','kind':'camera','streamUrl':'rtsp://user:secret@192.168.1.64:554/Streaming/Channels/102',
                      'incrementIds':['increment_001_ppe'],'taskDraft':{'incrementId':'increment_001_ppe','snapshotInterval':10},
                      'roi':[0,0,1,1]}
            with patch('api.configuration.manager', manager):
                save_inputs(InputsConfiguration(inputs=[source]))
                self.assertEqual(inputs()['inputs'][0]['taskDraft']['snapshotInterval'], 10)
                stored = json.loads((Path(tmp)/'input_sources.json').read_text(encoding='utf-8'))
                self.assertEqual(stored['inputs'][0]['streamUrl'], source['streamUrl'])
                save_inputs(InputsConfiguration(inputs=[]))
                self.assertEqual(inputs()['inputs'], [])
