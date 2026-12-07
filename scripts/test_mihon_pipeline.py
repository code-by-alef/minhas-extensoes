"""Fixtures for the #19 regression. Uses the protobuf runtime required by index_pb2."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import mihon_actions as actions
import mihon_git as source
import site_pending
import usagi_publish
import web_panel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/".github/scripts"))
import personal_build as build
from mihon_modules import PREFIX

spec = importlib.util.spec_from_file_location("personal_publisher", Path(build.__file__).with_name("publish-personal-repo.py"))
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)

T, C, M = "src/es/tumanga", "src/en/comix", "src/en/mangakatana"


class Pipeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = self.root/"artifacts"
        self.repo = self.root/"repo"
        self.repo.mkdir()

    def module(self, name):
        folder = self.root/name
        (folder/"src").mkdir(parents=True)
        (folder/"build.gradle.kts").write_text("// fixture")
        (folder/"src/Source.kt").write_text("// fixture")

    def release(self, module, version=1):
        suffix = module[4:].replace("/", ".")
        pkg, name = PREFIX+suffix, module.split("/")[-1]
        code = 106000+version
        ver = f"1.6.{version}"
        dest = self.bundle/module
        dest.mkdir(parents=True, exist_ok=True)
        stem = f"tachiyomi-{suffix}-v{ver}"
        with ZipFile(dest/(stem+".apk"), "w") as z:
            for filename in ("classes.dex", "AndroidManifest.xml", "320.png", "640.png"):
                z.writestr(filename, b"fixture")
        with ZipFile(dest/(stem+".jar"), "w") as z:
            z.writestr("Source.class", b"fixture")
            z.writestr("AndroidManifest.xml", f'<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{pkg}" android:versionName="{ver}" android:versionCode="{code}"/>')
        info = dict(module=suffix, packageName=pkg, name=name, versionCode=code, versionName=ver,
                    extensionLib="1.6", contentWarning=2, sources=[dict(id=44, name=name, lang="en", baseUrl="https://example.org")])
        meta = dict(applicationId=pkg, variantName="release", elements=[dict(versionCode=code, versionName=ver, outputFile=stem+".apk")])
        for filename, data in (("keiyoushi-source-info.json",info), ("output-metadata.json",meta)):
            (dest/filename).write_text(json.dumps(data))
        return dict(module=module, package=pkg, status="built")

    def publish(self, rows, *, fresh=False, reject=None):
        def key(apk):
            if reject and reject in str(apk):
                raise ValueError("Assinatura inválida")
            return "a"*64

        def badging(cmd, **_):
            info = json.loads((cmd[-1].parent/"keiyoushi-source-info.json").read_text())
            return (f"package: name='{info['packageName']}' versionCode='{info['versionCode']}' versionName='{info['versionName']}'\n"
                    "application-icon-320:'320.png'\napplication-icon-640:'640.png'\n")
        with (patch.object(publisher, "get_certificate_sha256", side_effect=key),
              patch.object(publisher, "aapt", return_value="aapt"),
              patch.object(publisher.subprocess, "check_output", side_effect=badging)):
            publisher.publish_valid(rows, self.bundle, self.repo, fresh)

    def test_missing_tumanga_two_valid_duplicate_and_invalid(self):
        for module in (C,M):
            self.module(module)
        rows = build.plan(self.root, "\n".join([T,C,M,C,"../bad"]), {}, [])
        self.assertEqual([r["status"] for r in rows], ["missing","selected","selected","duplicate","invalid"])
        rows[1:3] = [self.release(C), self.release(M)]
        self.publish(rows, fresh=True)
        self.assertEqual([r["status"] for r in rows], ["missing","ready","ready","duplicate","invalid"])
        self.assertEqual(len(publisher.catalogs(self.repo)[0]), 2)

    def test_compile_and_lint_failures_preserve_other_candidates_and_ignore_stale_output(self):
        for status in ("compile", "lint"):
            row = {"module":T, "status":"selected"}
            stale = self.root/T/"build/outputs/apk/release/old.apk"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"old")
            with patch.object(build, "ROOT", self.root), patch.object(build, "gradle", return_value=(status,"failed task")):
                build.build_one(row)
            self.assertFalse(stale.exists())
            self.assertEqual(row["status"], status)
        rows = [row, self.release(C), self.release(M)]
        self.publish(rows, fresh=True)
        self.assertEqual([r["status"] for r in rows], ["lint","ready","ready"])

    def test_signature_error_preserves_existing_version_icon_apk_and_index(self):
        rows = [self.release(C),self.release(M)]
        self.publish(rows, fresh=True)
        before, pb, meta = publisher.catalogs(self.repo)
        files = {p.relative_to(self.repo):p.read_bytes() for p in self.repo.rglob("*") if p.is_file() and "index" not in p.name}
        self.bundle = self.root/"next"
        update = [self.release(M,2), self.release(T)]
        self.publish(update, reject="mangakatana")
        after, pb2, meta2 = publisher.catalogs(self.repo)
        self.assertEqual([r["status"] for r in update], ["signing","ready"])
        for key in before:
            self.assertEqual(before[key],after[key])
        self.assertEqual(meta,meta2)
        for ext in pb.extensionList.extensions:
            self.assertIn(ext,pb2.extensionList.extensions)
        for p,data in files.items():
            self.assertEqual((self.repo/p).read_bytes(),data)
        snapshots = {p:p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.publish([dict(module=T,status="missing")])
        self.assertEqual(snapshots, {p:p.read_bytes() for p in snapshots})

    def test_commit_contains_local_sources_dependencies_only_and_preserves_staging(self):
        def git(*args):
            return source.git(self.root,*args)
        git("init","-b","main")
        git("config","user.name","Fixture")
        git("config","user.email","fixture@example.org")
        listing = self.root/source.LIST
        listing.write_text("")
        git("add",source.LIST)
        git("commit","-m","initial")
        for module in (T,C,"lib/demo"):
            self.module(module)
        (self.root/T/"build.gradle.kts").write_text('dependencies { implementation(project(":lib:demo")) }')
        listing.write_text(C+"\n"+T+"\n")
        (self.root/"other").touch()
        git("add","other")
        (self.root/T/"scratch.log").touch()
        sha = source.prepare(self.root,[T])
        self.assertEqual(git("show",sha+":"+source.LIST), T)
        self.assertEqual(git("diff","--cached","--name-only"),"other")
        self.assertIn(C, listing.read_text())
        self.assertTrue(git("ls-tree","-r",sha,"--","lib/demo/src"))
        self.assertFalse(git("ls-tree",sha,"--",C))
        self.assertFalse(git("ls-tree",sha,"--",T+"/scratch.log"))
        # A list-only commit can see the directory on disk but cannot build it on Actions.
        git("add",source.LIST)
        tree = git("write-tree")
        with self.assertRaisesRegex(ValueError, "ausente no commit"):
            source.verify_tree(self.root,tree)
        git("remote","add","origin","https://github.com/"+usagi_publish.REPOSITORY)
        with self.assertRaisesRegex(ValueError,"destino"):
            source.destination(self.root)

    def test_workflow_states_pending_reconciliation_and_legacy_blocker(self):
        target = {"module":M,"package":"test", "version":2,"url":"https://mangakatana.com/"}
        job = {"headSha":"abcdef","status":"in_progress","jobs":[]}
        actions.apply(target,job,[])
        self.assertEqual(target["category"],"acompanhamento")
        with patch.object(site_pending,"FILE",self.root/"pending.json"):
            web_panel.finish_outcomes("mihon",web_panel.Job("1",result={"outcomes":[target]}),{})
            job.update(status="completed",conclusion="failure",step="Read personal extension list",
                       reason="Extension does not exist: "+T,blocker=T)
            actions.apply(target,job,[])
            self.assertIn("não iniciou",target["error"])
            self.assertNotEqual(target["category"],"compilação")
            job.update(conclusion="success",modules=[dict(module=T,status="compile"),dict(module=M,status="ready")])
            actions.apply(target,job,[{"pkg":"test","code":2}])
            paneljob = web_panel.Job("2",result={"outcomes":[target]})
            web_panel.finish_outcomes("mihon",paneljob,{})
            self.assertTrue(target["partial"])
            self.assertEqual(paneljob.result["summary"]["built"],0)
            self.assertEqual(site_pending.select("mihon")[0]["status"],"resolved")

    def test_retry_failed_publish_only_without_regenerating(self):
        sha="a"*40
        base=dict(headSha=sha,databaseId=42,status="completed",jobs=[],modules=[dict(module=M,status="ready")])
        failure=dict(base,conclusion="failure",failedJob="publish",step="Push distribution branch",reason="HTTP 503")
        success=dict(base,conclusion="success")
        row=dict(module=M,url="https://mangakatana.com/",id="mihon:fixture",stage="catálogo",
                 options=dict(sourcePushed=True,package="test",version=2,commit=sha))
        with (patch.object(actions,"inspect",side_effect=[failure,success]),patch.object(actions,"head",return_value=sha),
              patch.object(actions,"catalog",side_effect=[[],[dict(pkg="test",code=2)]]),
              patch.object(actions,"gh") as gh,patch.object(actions.time,"sleep"),
              patch.object(web_panel,"process_url") as generator):
            result=web_panel.retry_site(web_panel.Job("retry"),"mihon",row,{})
        gh.assert_called_once_with("run","rerun","42","--failed","-R",actions.REPOSITORY)
        generator.assert_not_called()
        self.assertTrue(result["published"])
        self.assertEqual(result["remoteRetries"],1)
