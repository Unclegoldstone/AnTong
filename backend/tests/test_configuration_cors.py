"""Check the real app CORS policy without starting a socket event loop."""
import unittest
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
from main import app


class ConfigurationCorsTests(unittest.TestCase):
    def setUp(self):
        entry = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
        self.cors = entry.cls(app, **entry.kwargs)

    def test_browser_can_preflight_json_configuration_save(self):
        for origin in ('http://127.0.0.1:5173', 'http://localhost:5173'):
            with self.subTest(origin=origin):
                response = self.cors.preflight_response(Headers({
                    'origin': origin,
                    'access-control-request-method': 'PUT',
                    'access-control-request-headers': 'content-type',
                }))
                self.assertEqual(response.status_code, 200, response.body)
                self.assertIn('PUT', response.headers['access-control-allow-methods'])
                self.assertEqual(response.headers['access-control-allow-origin'], origin)

    def test_unknown_origin_remains_disallowed(self):
        response = self.cors.preflight_response(Headers({
            'origin': 'https://unknown.example',
            'access-control-request-method': 'PUT',
            'access-control-request-headers': 'content-type',
        }))
        self.assertEqual(response.status_code, 400)
