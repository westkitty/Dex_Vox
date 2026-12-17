"""Cloud tests use a descriptor clone double; APFS/native proof is separate."""
from hashlib import sha256
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

from cast_desk.native_caption_cache import CacheModelLease, CaptionCacheError, model_sources
from cast_desk.native_caption_host import CONFIG_PIN, ENABLE, WEIGHTS_PIN, configured_native_caption_host
from cast_desk.studio import Problem
from scripts.native_caption_integration_lab import inspect_model


class NativeCaptionCacheTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.temp=root/"private-temp"
        self.temp.mkdir()
        self.blobs=root/"models--example--whisper"/"blobs"
        self.blobs.mkdir(parents=True)
        self.model=self.blobs.parent/"snapshots"/("d"*40)
        self.model.mkdir(parents=True)
        self.sources={}
        self.pins={}
        for name,data,blob in (("config.json",b'{}',"a"*40),("weights.npz",b"fixture","b"*64)):
            source=self.blobs/blob
            source.write_bytes(data)
            os.chmod(source,0o644)
            (self.model/name).symlink_to("../../blobs/"+blob)
            self.sources[name]=source
            self.pins[name]=sha256(data).hexdigest()
        self.stop=Event()
        self.clone=Mock(side_effect=self.write_double)

    @staticmethod
    def write_double(source,destination,name):
        with os.fdopen(os.open(name,os.O_WRONLY | os.O_CREAT | os.O_EXCL,0o644,dir_fd=destination),"wb") as out:
            out.write(os.read(source,4096))

    def stage(self):
        return CacheModelLease(self.model,self.pins,self.stop,cloner=self.clone,temp_root=self.temp)

    def test_regular_private_exact_bytes_and_source_metadata_untouched(self):
        before={name:source.stat() for name,source in self.sources.items()}
        self.assertEqual(model_sources(self.model),(self.sources,True))
        lease=self.stage()
        self.addCleanup(lease.close)
        self.assertEqual(stat.S_IMODE(lease.path.stat().st_mode),0o700)
        for name,source in self.sources.items():
            file=lease.path/name
            self.assertNotEqual(file.stat().st_ino,source.stat().st_ino)
            self.assertEqual(stat.S_IMODE(file.lstat().st_mode),0o400)
            self.assertEqual(file.read_bytes(),source.read_bytes())
            self.assertTrue((self.model/name).is_symlink())
            self.assertEqual(source.stat().st_mode,before[name].st_mode)
            self.assertEqual(source.stat().st_mtime_ns,before[name].st_mtime_ns)
        lease.close()
        lease.close()
        self.assertEqual(list(self.temp.iterdir()),[])

    def _shared_weights(self):
        entry=self.sources["weights.npz"]
        shared_id="8e"+"c"*62
        shared=self.blobs.parent.parent/"blobs"/shared_id[:2]/shared_id
        shared.parent.mkdir(parents=True)
        entry.rename(shared)
        os.chmod(shared,0o444)
        entry.symlink_to("../../blobs/"+shared.parent.name+"/"+shared.name)
        return entry,shared

    def test_exact_installed_two_hop_graph_is_private_and_pin_verified(self):
        entry,shared=self._shared_weights()
        report=inspect_model(self.model,config_sha256=self.pins["config.json"],
                             weights_sha256=self.pins["weights.npz"])
        self.assertEqual(report["outcome"],"requires_regular_staging")
        self.assertEqual(report["assets"]["weights.npz"],{"shape":"shared_snapshot_link","pin_verified":True})
        self.assertNotIn(shared.name,str(report))
        self.assertNotEqual(shared.name,entry.name,"Repository and shared object IDs are independent")
        self.assertNotEqual(shared.name,self.pins["weights.npz"],"Object identity differs from content digest")
        self.assertEqual(model_sources(self.model)[0]["weights.npz"],shared)
        lease=self.stage()
        lease.close()
        self.assertTrue(entry.is_symlink())
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode),0o444)
        self.assertEqual(list(self.temp.iterdir()),[])

    def test_foreign_link_owner_or_terminal_cannot_be_admitted(self):
        _,shared=self._shared_weights()
        with patch("cast_desk.native_caption_cache.os.getuid",return_value=shared.stat().st_uid+1):
            with self.assertRaisesRegex(CaptionCacheError,"link owner"):
                self.stage()
            self.assertEqual(inspect_model(self.model)["outcome"],"unsupported_layout")
        # Exercise terminal owner independently without requiring chown.
        original=Path.lstat
        fake=Mock(wraps=shared.lstat())
        fake.st_mode=shared.lstat().st_mode
        fake.st_uid=shared.lstat().st_uid+1
        with patch.object(Path,"lstat",lambda path:fake if path==shared else original(path)):
            with self.assertRaisesRegex(CaptionCacheError,"blob owner"):
                self.stage()
        self.clone.assert_not_called()

    def test_shard_and_content_digest_mismatch_or_race_fail_closed(self):
        entry,shared=self._shared_weights()
        exact="../../blobs/"+shared.parent.name+"/"+shared.name
        for target in ("../../blobs/ab/"+shared.name, "../../blobs/"+shared.parent.name+"/"+("a"*64),
                       str(shared), "../../blobs/"+entry.name):
            with self.subTest(target=target):
                entry.unlink()
                entry.symlink_to(target)
                with self.assertRaises(CaptionCacheError):
                    self.stage()
        entry.unlink()
        alternate_id="fa"+"c"*62
        alternate=self.blobs.parent.parent/"blobs"/alternate_id[:2]/alternate_id
        alternate.parent.mkdir()
        alternate.write_bytes(b"not the approved data")
        entry.symlink_to("../../blobs/"+alternate_id[:2]+"/"+alternate_id)
        with self.assertRaisesRegex(CaptionCacheError,"checksum rejected"):
            self.stage()
        self.assertFalse(inspect_model(self.model,config_sha256=self.pins["config.json"],
                         weights_sha256=self.pins["weights.npz"])["assets"]["weights.npz"]["pin_verified"])
        self.assertEqual(list(self.temp.iterdir()),[])
        entry.unlink()
        entry.symlink_to(exact)
        # The race below recreates this link in place during staging.
        # Filesystems that recycle symlink inodes and quantize timestamps to
        # the clock tick (ext4 on coarse-HZ kernels) give the recreated link
        # a byte-identical stamp when the recording and the swap land in the
        # same tick, so fail-closed detection would never fire. Step past one
        # full clock tick so the recorded and post-swap stamps are distinct.
        time.sleep(0.05)

        def replace_repolink(source,destination,name):
            self.write_double(source,destination,name)
            if name=="weights.npz":
                entry.unlink()
                entry.symlink_to(exact)

        self.clone.side_effect=replace_repolink
        with self.assertRaisesRegex(CaptionCacheError,"cache changed"):
            self.stage()
        self.assertEqual(list(self.temp.iterdir()),[])

    def test_foreign_link_alias_alternate_safetensors_and_chained_blob_rejected(self):
        link=self.model/"weights.npz"
        blob=self.sources["weights.npz"]
        for target in (str(blob),"../../other/"+blob.name,"../../blobs/../blobs/"+blob.name):
            with self.subTest(target=target):
                link.unlink()
                link.symlink_to(target)
                with self.assertRaises(CaptionCacheError):
                    self.stage()
        link.unlink()
        link.symlink_to("../../blobs/"+blob.name)
        ambiguous=self.model/"weights.safetensors"
        ambiguous.symlink_to("missing-alternative")
        with self.assertRaises(CaptionCacheError):
            self.stage()
        ambiguous.unlink()
        blob.unlink()
        blob.symlink_to(self.sources["config.json"])
        with self.assertRaises(CaptionCacheError):
            self.stage()
        self.clone.assert_not_called()
        self.assertEqual(list(self.temp.iterdir()),[])

    def test_pin_mismatch_clone_error_and_cancellation_remove_partial_setup(self):
        good=self.pins["weights.npz"]
        self.pins["weights.npz"]="c"*64
        with self.assertRaisesRegex(CaptionCacheError,"checksum rejected"):
            self.stage()
        self.assertEqual(list(self.temp.iterdir()),[])
        self.pins["weights.npz"]=good
        self.clone.side_effect=CaptionCacheError("Private APFS model staging is unavailable.")
        with self.assertRaisesRegex(CaptionCacheError,"APFS"):
            self.stage()
        self.assertEqual(list(self.temp.iterdir()),[])

        def cancel(source,destination,name):
            self.write_double(source,destination,name)
            self.stop.set()

        self.clone.side_effect=cancel
        with self.assertRaisesRegex(CaptionCacheError,"stopped"):
            self.stage()
        self.assertEqual(list(self.temp.iterdir()),[])

    def test_host_passive_default_then_stage_on_open_remove_after_close(self):
        self._shared_weights()
        env={ENABLE:"1",CONFIG_PIN:self.pins["config.json"],WEIGHTS_PIN:self.pins["weights.npz"]}
        base="cast_desk.native_caption_host."
        with patch(base+"platform.system",return_value="Darwin"), \
             patch(base+"platform.machine",return_value="arm64"), \
             patch(base+"CacheModelLease",side_effect=lambda root,pins,stop:CacheModelLease(
                 root,pins,stop,cloner=self.clone,temp_root=self.temp)), \
             patch("scripts.native_resident_prefix_lab.NativeResidentLab") as factory:
            self.assertIsNone(configured_native_caption_host(self.model,synthetic=False,environ={}))
            host=configured_native_caption_host(self.model,synthetic=False,environ=env)
            self.assertTrue(host.available)
            factory.assert_not_called()
            self.clone.assert_not_called()
            factory.side_effect=RuntimeError("Private constructor failure")
            with self.assertRaisesRegex(Problem,"Microphone off"):
                host.open()
            self.assertEqual(list(self.temp.iterdir()),[])
            factory.side_effect=None
            lease=host.open()
            scratch=factory.call_args.args[0]
            self.assertEqual(scratch.parent,self.temp)
            worker=factory.return_value
            worker._poisoned=False
            worker._owned=None
            worker.close.side_effect=lambda:self.assertTrue(scratch.is_dir())
            self.assertTrue(lease.close())
            self.assertTrue(host.shutdown())
            self.assertEqual(list(self.temp.iterdir()),[])
