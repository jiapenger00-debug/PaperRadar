from datetime import date
from unittest.mock import patch

from aslite import db
from discovery import item
from test_library import LibraryTest


class CardSummaryTest(LibraryTest):
    def setUp(self):
        super().setUp()
        today=date.today().isoformat()
        self.ids=db.store([
            item('World Model','https://example.org/model',today,'论文',summary='A world model predicts robot motion.'),
            item('Diffusion Policy','https://example.org/policy',today,'论文',summary='A diffusion policy controls the robot.'),
            item('Registry','https://example.org/code',today,'代码',summary='A code repository.'),
        ])
        db.set_value('translation','{"provider":"minimax","fallback":true}')

    def generate(self,ids):
        return self.post('/api/paper-summaries',{'ids':ids})

    def test_fallback_caches_results_and_excludes_notes(self):
        first,second,_=self.ids
        self.post(f'/api/papers/{first}',{'note':'Private note'})
        requests=[]

        def respond(provider,model,key,system,payload):
            requests.append((provider,payload))
            self.assertNotIn('Private note',str(payload))
            if provider=='minimax':
                return {str(first):'这项研究用世界模型预测机器人的运动。',str(second):'Invalid English'}
            return {str(second):'这项研究用扩散策略控制机器人的动作。'}

        with patch('translation.credential',return_value='mock'),patch('translation.completion',side_effect=respond):
            initial=self.generate(self.ids).json
            self.assertEqual(self.generate(self.ids).json,initial)
        self.assertEqual(list(initial['items']),[str(first),str(second)])
        self.assertEqual([p for p,_ in requests],['minimax','deepseek'])
        self.assertEqual(list(requests[1][1]['papers']),[str(second)])
        self.assertIn('diffusion policy',requests[1][1]['terminology'])

    def test_missing_keys_and_batch_limit(self):
        with patch('translation.credential',return_value=''),patch('translation.completion') as complete:
            self.assertEqual(self.generate(self.ids).json,{'configured':False,'items':{}})
            self.assertEqual(self.generate([1,2,3,4,5]).status_code,400)
            complete.assert_not_called()
