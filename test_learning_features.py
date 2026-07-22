import os,sqlite3,tempfile,unittest
from datetime import date,timedelta
from unittest.mock import patch
import database,memoryservice,analyticsservice,studyplanservice


class LearningFeatureTest(unittest.TestCase):
 def setUp(self):
  h,self.path=tempfile.mkstemp('.db');os.close(h);self.p=patch.object(database,'DATABASE_NAME',self.path);self.p.start();database.create_table()
  c=sqlite3.connect(self.path);c.executemany("insert into users(id,username,email,password_hash) values(?,?,?,'x')",[(1,'a','a@x'),(2,'b','b@x')]);c.executemany("insert into documents(id,user_id,file_name,analysis) values(?,?,?,?)",[(10,1,'doc','topic'),(20,2,'foreign','topic')]);c.commit();c.close()
 def tearDown(self):self.p.stop();os.remove(self.path)

 def test_memory_threshold_sensitive_upsert_and_ownership(self):
  self.assertEqual(memoryservice.upsert_user_memory(1,'preference','x','y',.2),0)
  self.assertEqual(memoryservice.extract_memory_candidates('Sağlık durumumu hatırla'),[])
  mid=memoryservice.upsert_user_memory(1,'preference','answer','short',.9)
  self.assertEqual(memoryservice.upsert_user_memory(1,'preference','answer','long',.95),mid)
  self.assertEqual(len(memoryservice.get_user_memories(1)),1);self.assertEqual(memoryservice.get_user_memories(2),[])
  self.assertFalse(memoryservice.delete_user_memory(2,mid))

 def test_memory_disabled_context_limit_forget_and_invalid_text(self):
  memoryservice.upsert_user_memory(1,'weakness','sql','SQL joins are difficult',.95)
  self.assertLessEqual(len(memoryservice.build_memory_context(1,40)),40)
  self.assertEqual(memoryservice.forget_matching_memories(1,'SQL joins bunu unut'),1)
  self.assertEqual(memoryservice.extract_memory_candidates('{invalid json'),[])
  memoryservice.update_learning_profile(1,{'memory_enabled':False})
  self.assertEqual(memoryservice.process_memory_candidates(1,'kısa cevap ver'),[])
  self.assertEqual(memoryservice.build_memory_context(1),'')

 def test_events_idempotency_topic_and_no_fake_data(self):
  a=analyticsservice.record_study_event(1,'quiz_completed',topic='SQL',score=80,idempotency_key='same')
  b=analyticsservice.record_study_event(1,'quiz_completed',topic='sql',score=80,idempotency_key='same');self.assertEqual(a,b)
  analyticsservice.record_study_event(1,'flashcard_reviewed',topic='SQL',score=50,idempotency_key='f1')
  topic=analyticsservice.get_topic_performance(1)[0];self.assertEqual(topic['total_attempts'],2);self.assertTrue(0<=topic['mastery_score']<=100)
  self.assertIsNone(analyticsservice.get_dashboard_analytics(2)['average_quiz_score'])

 def test_streak(self):
  c=database.get_connection()
  for i in range(3):c.execute("insert into study_events(user_id,event_type,created_at) values(1,'chat_message',?)",(str(date.today()-timedelta(days=i)),))
  c.commit();c.close();self.assertEqual(analyticsservice.get_study_streak(1)['current_streak'],3)

 def _plan(self):return studyplanservice.create_dynamic_study_plan(1,'Final',[10],date.today(),date.today()+timedelta(days=5),30)

 def test_plan_validation_balance_and_foreign_document(self):
  plan=self._plan();self.assertTrue(all(t['estimated_minutes']<=30 for t in plan['tasks']))
  self.assertEqual(plan['tasks'][-2]['task_type'],'revision');self.assertEqual(plan['tasks'][-1]['task_type'],'quiz')
  with self.assertRaises(PermissionError):studyplanservice.create_dynamic_study_plan(1,'Bad',[20],date.today(),date.today()+timedelta(days=2),30)
  with self.assertRaises(ValueError):studyplanservice.create_dynamic_study_plan(1,'Bad',[10],date.today()-timedelta(days=1),date.today()+timedelta(days=1),30)
  with self.assertRaises(ValueError):studyplanservice.create_dynamic_study_plan(1,'Bad',[10],date.today(),date.today()+timedelta(days=1),5)

 def test_task_event_regeneration_cooldown_and_ownership(self):
  plan=self._plan();first=studyplanservice.complete_study_task(1,plan['tasks'][0]['id'],75)
  self.assertEqual(analyticsservice.get_dashboard_analytics(1)['total_study_minutes'],30)
  regenerated=studyplanservice.regenerate_remaining_plan(1,plan['id']);self.assertEqual(next(t for t in regenerated['tasks'] if t['id']==first['id'])['status'],'completed')
  pending=[t['task_date'] for t in regenerated['tasks'] if t['status']=='rescheduled'];self.assertGreater(len(set(pending)),1)
  with self.assertRaises(ValueError):studyplanservice.regenerate_remaining_plan(1,plan['id'])
  with self.assertRaises(PermissionError):studyplanservice.complete_study_task(2,plan['tasks'][1]['id'])
  with self.assertRaises(PermissionError):studyplanservice.pause_study_plan(2,plan['id'])

 def test_personalization_mode_and_user_isolation(self):
  memoryservice.update_learning_profile(1,{'explanation_style':'examples','preferred_answer_length':'short'})
  memoryservice.upsert_user_memory(1,'weakness','sql','joins',.95)
  analyticsservice.record_study_event(1,'quiz_completed',topic='joins',score=30,idempotency_key='weak')
  general=memoryservice.build_personalization_context(1,'general','hello');tutor=memoryservice.build_personalization_context(1,'tutor','teach')
  self.assertIn('short',general);self.assertIn('WEAK TOPICS',tutor);self.assertNotIn('joins',memoryservice.build_personalization_context(2,'tutor','teach'))

 def test_extended_profile_values_are_persisted_and_validated(self):
  saved=memoryservice.update_learning_profile(1,{'preferred_language':'tr','explanation_style':'balanced','preferred_difficulty':'adaptive','learning_method':'mixed','daily_study_minutes':45,'show_sources':True,'quiz_me':True})
  self.assertEqual(saved['explanation_style'],'balanced');self.assertEqual(saved['daily_study_minutes'],45);self.assertEqual(saved['quiz_me'],1)
  self.assertIn('Kaynak göster',memoryservice.build_memory_context(1))
  with self.assertRaises(ValueError):memoryservice.update_learning_profile(1,{'learning_method':'invalid'})


if __name__=='__main__':unittest.main()
