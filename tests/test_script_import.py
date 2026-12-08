import tempfile
import unittest
from unittest.mock import patch
from cast_desk.script_import import create, preview
from cast_desk.studio import Problem, Studio

class ScriptImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.studio=Studio(self.tmp.name)
        self.data={"version":1,"title":"Fixture scene","lines":[
            {"speaker":"dexgpt","text":"The source is intact.","gap_ms":125},
            {"speaker":"codec","text":"The second line.","gap_ms":875}]}

    def test_preview_is_read_only_and_create_idempotent(self):
        n=len(self.studio.scenes())
        result=preview(self.data)
        self.assertEqual(result["pause_samples"],24000)
        self.assertEqual(len(self.studio.scenes()),n)
        self.assertEqual(result["script"],self.data)
        new=create(self.studio,self.data,result["digest"],"id-a")
        self.assertEqual(create(self.studio,self.data,result["digest"],"id-a"),
                         {"id":new["id"],"replayed":True})
        scene=self.studio.scene(new["id"])
        self.assertEqual([l["gap"] for l in scene["lines"]],[125,875])
        self.assertEqual([l["speaker"] for l in scene["lines"]],["dexgpt","codec"])
        self.assertEqual(len(self.studio.scenes()),n+1)

    def test_invalid_or_changed_script_creates_nothing(self):
        n=len(self.studio.scenes())
        result=preview(self.data)
        self.data["lines"][0]["text"]="Changed after preview."
        with self.assertRaises(Problem):
            create(self.studio,self.data,result["digest"],"id-a")
        for key,bad in (("gap_ms",True),("gap_ms",5001),("speaker","absent"),("text","A"*701)):
            with self.subTest(key=key,bad=bad):
                row=self.data["lines"][0]
                old=row[key];row[key]=bad
                with self.assertRaises(Problem):
                    preview(self.data)
                row[key]=old
        self.assertEqual(len(self.studio.scenes()),n)

    def test_failure_rolls_back_scene_and_retry_uses_same_id(self):
        n=len(self.studio.scenes())
        result=preview(self.data)
        insert=self.studio._insert
        def at_line(*args):
            if args[3]==1:
                raise RuntimeError("Injected fixture")
            return insert(*args)
        with patch.object(self.studio,"_insert",side_effect=at_line), self.assertRaises(RuntimeError):
            create(self.studio,self.data,result["digest"],"id-a")
        self.assertEqual(len(self.studio.scenes()),n)
        self.assertFalse(create(self.studio,self.data,result["digest"],"id-a")["replayed"])

if __name__=="__main__":unittest.main()
