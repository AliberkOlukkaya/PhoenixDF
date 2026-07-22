import json,os,tempfile,unittest
from unittest.mock import patch
import database,documentservice
from app import app

class DocumentWorkspaceApiTests(unittest.TestCase):
    def setUp(self):
        handle,self.path=tempfile.mkstemp(suffix=".db");os.close(handle)
        self.db_patch=patch.object(database,"DATABASE_NAME",self.path);self.db_patch.start();database.create_table()
        connection=database.get_connection()
        connection.execute("INSERT INTO users(id,username,email,password_hash) VALUES(1,'u','u@test','x')")
        material={"summary":"## Özet","key_concepts":["çekirdek"],"quiz":[{"question":"S?","options":["A","B"],"correct_answer":"A"}],"flashcards":[{"question":"Q","answer":"A"}]}
        connection.execute("INSERT INTO documents(id,user_id,file_name,analysis,pdf_text,study_material,status) VALUES(1,1,'doc.pdf','## Analiz','bir iki üç dört',?,'ready')",(json.dumps(material),))
        connection.execute("INSERT INTO document_chunks(document_id,chunk_index,chunk_text,page_number) VALUES(1,0,'bir iki',1)")
        connection.commit();connection.close();app.config.update(TESTING=True,SECRET_KEY="test-secret")
        self.client=app.test_client()
        with self.client.session_transaction() as state:state["user_id"]=1;state["csrf_token"]="token"
    def tearDown(self):
        self.db_patch.stop()
        try:os.remove(self.path)
        except FileNotFoundError:pass
    def test_document_returns_material_and_real_statistics(self):
        response=self.client.get("/api/v1/documents/1");self.assertEqual(200,response.status_code)
        data=response.get_json()["data"];self.assertEqual(4,data["statistics"]["word_count"]);self.assertEqual(1,data["statistics"]["chunk_count"]);self.assertEqual("Q",data["study_material"]["flashcards"][0]["question"])
    @patch("api.submit_material_job",return_value=True)
    def test_material_retry_starts_real_background_job_boundary(self,submit):
        response=self.client.post("/api/v1/documents/1/materials",headers={"X-CSRF-Token":"token"})
        self.assertEqual(202,response.status_code);submit.assert_called_once_with(1,1)
    @patch("api.enqueue_material_job",return_value=({"id":"job-1","status":"queued"},True))
    def test_only_failed_material_can_be_regenerated(self,submit):
        response=self.client.post("/api/v1/documents/1/flashcards/regenerate",headers={"X-CSRF-Token":"token"})
        self.assertEqual(202,response.status_code);submit.assert_called_once_with(1,1,"flashcards","detailed","tr",False);self.assertEqual("job-1",response.get_json()["data"]["job_id"])
    @patch("api.enqueue_material_job",return_value=({"id":"summary-job","status":"queued"},True))
    def test_summary_mode_language_and_force_reach_job_service(self,enqueue):
        response=self.client.post("/api/v1/documents/1/summary/regenerate",headers={"X-CSRF-Token":"token"},json={"summary_mode":"comprehensive","language":"en","force_regenerate":True})
        self.assertEqual(202,response.status_code);enqueue.assert_called_once_with(1,1,"summary","comprehensive","en",True)
    @patch("api.generate_ai_response",return_value={"answer":"Belge yanıtı","sources":[],"mode":"document","confidence":"high","used_context":True,"follow_up_questions":[]})
    def test_document_chat_keeps_document_context_and_persists_messages(self,generate):
        created=self.client.post("/api/v1/chats",headers={"X-CSRF-Token":"token"},json={"title":"doc.pdf","session_type":"document","document_id":1})
        self.assertEqual(201,created.status_code);session_id=created.get_json()["data"]["id"]
        sent=self.client.post(f"/api/v1/chats/{session_id}/messages",headers={"X-CSRF-Token":"token"},json={"message":"Ana konu nedir?"})
        self.assertEqual(201,sent.status_code);self.assertEqual(1,generate.call_args.args[3])
        thread=self.client.get(f"/api/v1/chats/{session_id}").get_json()["data"]
        self.assertEqual(["user","assistant"],[item["role"] for item in thread["messages"]])
    def test_quiz_and_flashcard_progress_use_versioned_api(self):
        quiz=self.client.post("/api/v1/documents/1/quiz-results",headers={"X-CSRF-Token":"token"},json={"questions_count":1,"correct_answers":1})
        self.assertEqual(201,quiz.status_code);self.assertEqual(100.0,quiz.get_json()["data"]["score"])
        card=self.client.post("/api/v1/documents/1/flashcards/0/progress",headers={"X-CSRF-Token":"token"},json={"mastered":True})
        self.assertEqual(200,card.status_code);self.assertTrue(card.get_json()["data"]["mastered"])

    def test_broken_flashcards_do_not_fail_whole_document(self):
        generated={"summary":{"overview":"Yeterli özet","sections":[]},"analysis":{"study_advice":"Çalış","learning_points":[]},"quiz":[{"question":"S?","options":["A","B"],"correct_answer":"A"}]}
        def section(_source,name,*_options):
            if name=="flashcards":raise ValueError("broken json")
            return {name:generated[name]} if name in {"summary","quiz"} else generated[name]
        with patch.object(documentservice,"get_document_by_id",return_value={"study_material":None}),patch.object(documentservice,"generate_material_section",side_effect=section),patch.object(documentservice,"update_document_processing") as update:
            failures=documentservice._generate_sections(1,1,"analysis")
        self.assertEqual(failures,["flashcards"])
        self.assertTrue(any(call.kwargs.get("flashcards_status")=="failed" for call in update.call_args_list))
        self.assertEqual(update.call_args.kwargs["status"],"ready")

if __name__=="__main__":unittest.main()
