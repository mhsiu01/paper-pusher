from email.message import Message
import http.client
import io
import threading
import unittest
import urllib.error
from unittest.mock import patch

from paperpusher import net


class NetworkTests(unittest.TestCase):
    def test_success_and_socket_timeout(self):
        with patch.object(net.urllib.request, 'urlopen', return_value=io.BytesIO(b'{"ok": true}')) as opened:
            self.assertEqual(net._http('https://example.com'), {'ok': True})
        self.assertEqual(opened.call_args.kwargs['timeout'], 10)

    def test_rate_limit_has_specific_type(self):
        error = urllib.error.HTTPError('https://example.com', 429, 'busy', Message(), None)
        with patch.object(net.urllib.request, 'urlopen', side_effect=error):
            with self.assertRaises(net.RateLimited) as caught:
                net._http('https://example.com')
        self.assertIsInstance(caught.exception, net.FetchError)
        self.assertIn('429', str(caught.exception))

    def test_retries_are_bounded(self):
        with patch.object(net.urllib.request, 'urlopen', side_effect=urllib.error.URLError('offline')) as opened, patch.object(net.time, 'sleep') as sleep:
            with self.assertRaisesRegex(net.FetchError, 'offline'):
                net._http('https://example.com', tries=20)
        self.assertEqual(opened.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    def test_bad_json_and_http_client_errors(self):
        with patch.object(net.urllib.request, 'urlopen', return_value=io.BytesIO(b'{')):
            with self.assertRaisesRegex(net.FetchError, 'JSON'):
                net._http('https://example.com')
        with patch.object(net.urllib.request, 'urlopen', side_effect=http.client.RemoteDisconnected('closed')), patch.object(net.time, 'sleep'):
            with self.assertRaisesRegex(net.FetchError, 'closed'):
                net._http('https://example.com')

    def test_budget_limits_socket_timeout_and_retry_delay(self):
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(net.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(net.time, 'sleep', side_effect=sleep), patch.object(net.urllib.request, 'urlopen', side_effect=urllib.error.URLError('offline')) as opened:
            with net.budget(1.5):
                with self.assertRaisesRegex(net.FetchError, 'budget'):
                    net._http('https://example.com')
        self.assertEqual([call.kwargs['timeout'] for call in opened.call_args_list], [1.5, 0.5])
        self.assertEqual(clock[0], 1.5)

    def test_limiter_wait_uses_budget(self):
        limiter = net.Limiter(1)
        limiter.last = 1.0
        with patch.object(net.time, 'monotonic', return_value=1.0), patch.object(net.time, 'sleep') as sleep:
            with net.budget(0.5):
                with self.assertRaisesRegex(net.FetchError, 'budget'):
                    limiter.wait()
        sleep.assert_called_once_with(0.5)

    def test_nested_budget_restores_outer_deadline(self):
        clock = [0.0]
        with patch.object(net.time, 'monotonic', side_effect=lambda: clock[0]):
            with net.budget(10):
                with net.budget(2):
                    self.assertEqual(net._remaining(), 2)
                clock[0] = 3
                self.assertEqual(net._remaining(), 7)
        self.assertIsNone(net._remaining())

    def test_budget_is_thread_local(self):
        result = []
        with net.budget(10):
            thread = threading.Thread(target=lambda: result.append(net._remaining()))
            thread.start()
            thread.join()
        self.assertEqual(result, [None])

    def test_api_parameters_and_service_error(self):
        with patch.object(net.s2_limiter, 'wait'), patch.object(net, '_http', return_value={'code': 400, 'message': 'bad query'}):
            with self.assertRaisesRegex(net.FetchError, 'bad query'):
                net.s2('/paper', {'q': 'a b'})
        with patch.object(net.oa_limiter, 'wait'), patch.object(net, '_http', return_value={}) as fetch:
            net.oa('/works', {'search': 'a b'})
        self.assertIn('search=a+b', fetch.call_args.args[0])
        self.assertIn('mailto=', fetch.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
