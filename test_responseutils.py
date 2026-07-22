import os,tempfile,unittest
from unittest.mock import patch
import database,LLMservice
from responseutils import normalize_assistant_response,normalize_flashcards

class ResponseNormalizerTests(unittest.TestCase):
 def test_chat_shapes_and_escaped_newlines(self):
  cases=[("plain","plain"),('{"answer":"Başlık\\n\\n- Madde"}',"Başlık\n\n- Madde"),('{"message":"ok"}',"ok"),('{"content":"ok"}',"ok"),('{"response":"ok"}',"ok"),('{"data":{"message":"ok"}}',"ok"),('"{\\"answer\\":\\"nested\\"}"',"nested"),('prefix {"answer":"inside"} suffix',"inside")]
  for payload,expected in cases:self.assertEqual(expected,normalize_assistant_response(payload)["message"])
 def test_flashcard_aliases_filter_and_deduplicate(self):
  cards=normalize_flashcards({"flashcards":[{"front":"A","back":"B"},{"question":"A","answer":"duplicate"},{"term":"T","definition":"D"},{"title":"X","content":"Y"},{"front":"","back":"bad"},{"no":"fields"}]})
  self.assertEqual(["A","T","X"],[x["front"] for x in cards])
 def test_summary_direct_and_map_reduce_are_bounded(self):
  complete="# Belge Özeti\n\n## Genel Bakış\n\n"+("bilgi "*150)+"."
  with patch.object(LLMservice,"_summary_call",return_value=complete) as call:
   result=LLMservice.generate_summary("kısa");self.assertEqual(complete,result["full_markdown"]);self.assertEqual("detailed",result["mode"]);self.assertEqual(1,call.call_count)
  with patch.object(LLMservice,"_summary_call",return_value=complete) as call:
   result=LLMservice.generate_summary("x "*50000,"comprehensive");self.assertEqual("comprehensive",result["mode"]);self.assertGreater(result["generation_metrics"]["map_batch_count"],6);self.assertGreater(call.call_count,7)
 def test_finish_reason_length_is_not_accepted(self):
  token=LLMservice._last_finish_reason.set("length")
  try:
   with patch.object(LLMservice,"call_llm",return_value="yarım çıktı"):
    with self.assertRaises(LLMservice.StructuredOutputError):LLMservice._summary_call("source","summary",100)
  finally:LLMservice._last_finish_reason.reset(token)

class MaterialJobTests(unittest.TestCase):
 def setUp(self):
  h,self.path=tempfile.mkstemp('.db');os.close(h);self.p=patch.object(database,'DATABASE_NAME',self.path);self.p.start();database.create_table();c=database.get_connection();c.execute("insert into users(id,username,email,password_hash) values(1,'u','u@x','x')");c.execute("insert into documents(id,user_id,file_name) values(1,1,'d')");c.commit();c.close()
 def tearDown(self):self.p.stop();os.remove(self.path)
 def test_duplicate_active_job_is_idempotent_and_poll_is_read_only(self):
  first,created=database.create_or_get_material_job(1,1,"summary");second,created_again=database.create_or_get_material_job(1,1,"summary")
  self.assertTrue(created);self.assertFalse(created_again);self.assertEqual(first["id"],second["id"])
  before=database.get_material_job(first["id"],1);after=database.get_material_job(first["id"],1);self.assertEqual(before,after)
  database.update_material_job(first["id"],"failed","SUMMARY_GENERATION_FAILED");third,new=database.create_or_get_material_job(1,1,"summary");self.assertTrue(new);self.assertNotEqual(first["id"],third["id"])
 def test_sqlite_text_preserves_long_summary(self):
  value="özet "*20000;c=database.get_connection();c.execute("update documents set study_material=? where id=1",(value,));c.commit();stored=c.execute("select study_material from documents where id=1").fetchone()[0];c.close();self.assertEqual(value,stored)

if __name__=='__main__':unittest.main()
