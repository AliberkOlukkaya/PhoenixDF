import unittest
import io
from unittest.mock import Mock,patch

import cache
import dashboardservice
import embeddingservice

class PerformanceInfrastructureTests(unittest.TestCase):
    def tearDown(self):
        cache.app_cache.clear()

    def test_embedding_model_is_reused_and_batch_encode_is_single_call(self):
        fake=Mock();fake.encode.return_value=Mock(tolist=lambda:[[1.0,0.0],[0.0,1.0]])
        original=embeddingservice._model;embeddingservice._model=fake
        try:
            result=embeddingservice.create_embeddings(["bir","iki"],batch_size=32)
            self.assertEqual(2,len(result));fake.encode.assert_called_once()
            self.assertIs(embeddingservice.get_embedding_model(),fake)
        finally:embeddingservice._model=original

    def test_ttl_cache_is_bounded_and_user_keys_do_not_collide(self):
        subject=cache.TTLCache(max_size=2)
        subject.set("dashboard:1",{"user":1});subject.set("dashboard:2",{"user":2})
        self.assertEqual(1,subject.get("dashboard:1")["user"])
        self.assertEqual(2,subject.get("dashboard:2")["user"])
        subject.set("dashboard:3",{"user":3})
        self.assertIsNone(subject.get("dashboard:1"))

    @patch("dashboardservice.get_today_study_tasks",return_value=[])
    @patch("dashboardservice.get_chat_sessions_by_user",return_value=[])
    @patch("dashboardservice.get_user_documents",return_value=[])
    @patch("dashboardservice.get_dashboard_analytics",return_value={})
    @patch("dashboardservice.get_user",return_value={"id":77})
    def test_dashboard_second_read_uses_user_scoped_cache(self,user,analytics,docs,chats,tasks):
        first=dashboardservice.get_dashboard_data(77);second=dashboardservice.get_dashboard_data(77)
        self.assertEqual(first,second);user.assert_called_once_with(77);analytics.assert_called_once_with(77)

    def test_upload_returns_background_status_without_processing_inline(self):
        from app import app
        client=app.test_client()
        with client.session_transaction() as state:state["user_id"]=1;state["csrf_token"]="token"
        with patch("api.save_document",return_value=42),patch("api.submit_document_job",return_value=True):
            response=client.post("/api/v1/document-jobs",headers={"X-CSRF-Token":"token"},
                data={"pdf_file":(io.BytesIO(b"%PDF-1.4"),"sample.pdf")},content_type="multipart/form-data")
        self.assertEqual(202,response.status_code);self.assertEqual("uploaded",response.json["data"]["status"])

if __name__=="__main__":unittest.main()
