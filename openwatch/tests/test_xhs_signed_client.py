import unittest

from xhs_signed_client import XhsSignedClient


class Response:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class Session:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if "comment/page" in url:
            return Response({"success": True, "data": {}})
        return Response({"success": True, "data": {"notes": []}})

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return Response({"success": True, "data": {"items": []}})


class Signer:
    def sign_headers_get(self, **kwargs):
        self.get_kwargs = kwargs
        return {"x-s": "signed-get"}

    def sign_headers_post(self, **kwargs):
        self.post_kwargs = kwargs
        return {"x-s": "signed-post"}


class XhsSignedClientTest(unittest.TestCase):
    def test_signed_list_and_detail_requests_keep_cookie_local(self):
        session = Session()
        signer = Signer()
        client = XhsSignedClient("a1=private; web_session=session", session=session, signer=signer)

        self.assertEqual(client.list_creator_notes("creator", "profile-token", "pc_user"), [])
        self.assertEqual(client.get_note("note-1", "note-token", "pc_user", "creator"), {})
        self.assertEqual(client.get_top_level_comment_page("note-1", "comment-token"), {})

        self.assertEqual(session.calls[0][0], "GET")
        self.assertIn("user_posted", session.calls[0][1])
        self.assertIn("xsec_token=profile-token", session.calls[0][1])
        self.assertEqual(session.calls[1][0], "POST")
        self.assertIn("/feed", session.calls[1][1])
        self.assertEqual(signer.post_kwargs["cookies"], "a1=private; web_session=session")
        self.assertEqual(session.calls[1][2]["cookies"]["a1"], "private")
        self.assertEqual(session.calls[2][0], "GET")
        self.assertIn("comment/page", session.calls[2][1])
        self.assertIn("xsec_token=comment-token", session.calls[2][1])

