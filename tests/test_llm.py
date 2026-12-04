import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import hashlib
import contextlib
import io
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODULE = Path(__file__).parents[1] / 'app/Local AI/llm.py'
spec = importlib.util.spec_from_file_location('llm', MODULE)
llm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(llm)

# The machine, and for the desktop the cable to Legion, that offers each target.
TARGETS = {'desktop':('desktop',False), 'legtop':('desktop',True), 'legion':('legion',False),
           'deck':('deck',False), 'macbook':('macbook',False)}


@contextlib.contextmanager
def on_host(host, cable=False):
    with patch.object(llm,'local_host',return_value=host), patch.object(llm,'legion_cable',return_value=cable):
        yield


def run_cli(*arguments, target='desktop'):
    """llm.py's command line, in process, on the machine that offers target."""
    out,err=io.StringIO(),io.StringIO()
    with on_host(*TARGETS[target]), patch.object(llm.sys,'argv',['llm',*arguments]), \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            llm.main();code=0
        except SystemExit as exit:
            code=exit.code or 0
    return code,out.getvalue(),err.getvalue()


def standalone_flash_fixture(host):
    """A standalone Flash preset, though neither host offers one any more: the
    engine still builds their commands (Vulkan on the desktop, CUDA on Legion)."""
    if host=='desktop':
        spec=llm.MANIFEST['profiles']['desktop']
        with patch.dict(spec,contexts={**spec['contexts'],'FLASH_NEXT':131072},
                        context_presets={**spec['context_presets'],'FLASH_NEXT':[131072]},
                        flash_next={'quant':'Q2_0','gpu_expert_layers':7}):
            return llm.resolve_profile('desktop','flash-q2')
    spec=llm.MANIFEST['profiles']['legion']
    with patch.dict(spec,contexts={**spec['contexts'],'FLASH_IQ1':131072},
                    context_presets={**spec['context_presets'],'FLASH_IQ1':[131072]},
                    flash_options={**spec.get('flash_options',{}),'FLASH_IQ1':{'quant':'IQ1_S','gpu_expert_layers':2}},
                    context_tuning={k:v for k,v in spec['context_tuning'].items() if k!='FLASH_IQ1'}):
        return llm.resolve_profile('legion','flash-iq1')


class ProfileTests(unittest.TestCase):
    def test_legtop_has_host_specific_vram_reserves(self):
        combined=llm.resolve_profile('legtop','flash-iq4')
        self.assertEqual(llm.vram_reserve(combined,'legion'),256)
        self.assertEqual(llm.vram_reserve(combined,'desktop'),768)
        self.assertEqual(llm.vram_reserve(llm.resolve_profile('legion','UD_IQ2_XS'),'legion'),256)
        with patch.dict(llm.MANIFEST['profiles']['legtop'],reserve_vram_mib_by_host={'legion':-1}):
            with self.assertRaisesRegex(ValueError,'VRAM reserves'):
                llm.resolve_profile('legtop','flash-iq4')

    def test_start_enforces_each_hosts_vram_margin(self):
        for desktop_free,legion_free,unresident,accepted,model,legion_ram in [(1500,400,0,True,'flash-iq4',16384),(740,400,0,False,'flash-iq4',16384),
                                                           (1500,200,0,False,'flash-iq4',16384),(1500,400,700,True,'flash-iq4',16384),
                                                           (1500,400,800,False,'flash-iq4',16384),
                                                           (1500,400,0,False,'flash-iq4',2000)]:
            with self.subTest(desktop=desktop_free,legion=legion_free,unresident=unresident):
                saves=[]
                class FakeHost:
                    def __init__(self,name):self.name=name
                    @contextlib.contextmanager
                    def lock(self):yield
                    def call(self,action,data=None,timeout=60):
                        if action=='save':saves.append(self.name)
                        if action=='state':return None
                        if action=='gpu_idle':return {'status':'active','waited_s':0}
                        if action=='ready':return {'health':{'status':'ok'},'memory':{'residency':{'unresident_mib':unresident}}}
                        if action=='status':return {'memory':{self.name:{'free_mib':desktop_free if self.name=='desktop' else legion_free}}}
                        if action=='ram':return {'available_mib':legion_ram if self.name=='legion' else 16384}
                        return True
                profile=llm.resolve_profile('legtop',model)
                with patch.object(llm,'Host',FakeHost),patch.object(llm,'local_host',return_value='desktop'), \
                     patch.object(llm,'agent',return_value=None),patch.object(llm,'update_pi'), \
                     patch.object(llm,'api',side_effect=lambda path: {'status':'ok'} if path=='/health' else
                                  {'default_generation_settings':{'n_ctx':profile['context']}}):
                    if accepted:
                        llm.run_start(profile);self.assertEqual(set(saves),{'desktop','legion'})
                    else:
                        with self.assertRaisesRegex(RuntimeError,'insufficient application RAM' if legion_ram<3072 else 'insufficient free VRAM') as failure:llm.run_start(profile)
                        if unresident and model=='flash-iq4':
                            self.assertIn('700 MiB free after pending GPU allocations',str(failure.exception))
                            self.assertIn('1500 MiB raw free, 800 MiB unresident, 768 MiB required',str(failure.exception))
                        self.assertEqual(saves,[])

    def test_all_model_families_keep_the_application_reserve(self):
        for mode,spec in llm.MANIFEST['profiles'].items():
            for model in spec['contexts']:
                with self.subTest(mode=mode,model=model):
                    profile=llm.resolve_profile(mode,model)
                    # The user set smaller reserves on the two small machines,
                    # and Legion's GPU (no screen once HDMI is out) keeps 256 MiB.
                    self.assertEqual(profile['reserve_ram_mib'],{'deck':1024,'macbook':1024}.get(mode,3072))
                    for host in ('desktop','legion') if mode=='legtop' else (mode,):
                        self.assertEqual(llm.vram_reserve(profile,host),
                                         {'desktop':768,'legion':256}[host] if mode=='legtop' else {'legion':256}.get(mode,896))

    def test_iq4_keeps_real_vram_and_legion_ram_reserve(self):
        p=llm.resolve_profile('legtop','flash-iq4')
        self.assertFalse(p.get('allow_gpu_paging',False))
        self.assertEqual(llm.ram_reserve(p,'legion'),3072)
        with self.assertRaisesRegex(ValueError,'RAM reserves'):
            llm.ram_reserve({**p,'reserve_ram_mib_by_host':{'legion':-1}},'legion')

    def test_profiles_displays_context_specific_mtp_depth(self):
        tuning={'UD_Q3_K_XL':{'65536':{'settings':{'mtp_depth':6}}},'UD_IQ3_XXS':{'131072':{'settings':{'mtp_depth':3}}}}
        with patch.dict(llm.MANIFEST['profiles']['desktop'],context_tuning=tuning):
            _,text,_=run_cli('profiles',target='desktop')
        self.assertRegex(text,r'3.8_27b-q3kxl-64k\s+6')
        self.assertRegex(text,r'3.8_27b-iq3xxs-128k\s+3')

    def test_profiles_displays_each_contexts_speed_without_raw_token_counts(self):
        tuning={'UD_Q3_K_XL':{'65536':{'validation':{'benchmark_version':5,'coding_tps':[10,20]}}},
                'UD_IQ3_XXS':{'131072':{'validation':{'benchmark_version':5,'coding_tps':[20,40]}}}}
        with patch.dict(llm.MANIFEST['profiles']['desktop'],context_tuning=tuning):
            _,text,_=run_cli('profiles',target='desktop')
        self.assertRegex(text,r'~15\s+3.8_27b-q3kxl-64k\s+\d')
        self.assertRegex(text,r'~30\s+3.8_27b-iq3xxs-128k\s+\d')
        self.assertNotIn('flash-q2',text)
        self.assertLess(text.index('3.8_27b-iq3xxs-128k'),text.index('~15'))
        self.assertNotIn('131,072',text)
        self.assertNotIn(' tokens)',text)

    def test_profiles_sorts_by_speed_with_aligned_columns(self):
        for mode in TARGETS:
            with self.subTest(mode=mode):
                _,text,_=run_cli('profiles',target=mode)
                lines=[line for line in text.splitlines() if line.startswith('  ') and line.split()[0]!='tok/s']
                self.assertEqual(text.count('  tok/s name'),1)
                expected=[]
                for name,(model,size) in llm.named_presets(mode).items():
                    validation=llm.MANIFEST['profiles'][mode]['context_tuning'][model][str(size)].get('validation',{})
                    expected.append((name,llm.measured_speed_summary(validation)[0]))
                expected.sort(key=lambda row:-row[1])
                actual=[line.split()[1] for line in lines]
                self.assertEqual(actual,[name for name,speed in expected])
                self.assertEqual(len({line.index(name) for line,name in zip(lines,actual)}),1)
        self.assertEqual(llm.measured_speed_summary({})[0],-llm.math.inf)

    def test_the_speed_shown_is_the_first_code_and_edit_answers(self):
        # Repeated answers (copied by n-gram drafting) are left out.
        self.assertEqual(llm.measured_speed_label({'benchmark_version':5,'coding_tps':[115.8,119.8,309.1,422.9]}),'117.8 tok/s')
        self.assertEqual(llm.measured_speed_label({'benchmark_version':5,'coding_tps':[13.79]}),'13.8 tok/s')
        self.assertEqual(llm.measured_speed_label({'coding_tps':[13.79]}),'historical 13.8 tok/s')
        for values in ([],[0],[10,float('nan')],[float('inf')],[-1],[True]):
            with self.subTest(values=values):
                self.assertEqual(llm.measured_speed_label({'coding_tps':values}),'unmeasured')

    def test_cpu_output_override_is_separate_from_flash_draft_device(self):
        for mode,model in [('desktop','flash-q2'),('legion','flash-iq1'),('legtop','flash-iq4'),('desktop','3.8_27b-q3kxl')]:
            with self.subTest(mode=mode,model=model):
                profile=standalone_flash_fixture(mode) if model.startswith('flash') and mode!='legtop' else llm.resolve_profile(mode,model);profile['cpu_output']=True
                args=llm.server_command(profile)
                self.assertIn('output.weight=CPU',args[args.index('--override-tensor')+1])
                if profile.get('engine')=='flash-next':
                    self.assertEqual(args[args.index('--spec-draft-device')+1], 'CUDA0' if mode=='legion' else 'Vulkan0')

    def test_dense_cpu_ffn_override_keeps_attention_and_draft_on_gpu(self):
        profile=llm.resolve_profile('desktop','3.8_27b-q3kxl')
        profile['cpu_ffn_layers']=[63,62,63]
        command=llm.server_command(profile)
        self.assertEqual(command[command.index('--override-tensor')+1],
                         r'blk\.(62|63)\.ffn_(gate|up|down)\.weight=CPU')
        self.assertEqual(command[command.index('--n-gpu-layers')+1],'99')
        profile['cpu_ffn_layers']=[64]
        with self.assertRaisesRegex(ValueError,'27B CPU FFN layer indices'):
            llm.server_command(profile)

    def test_context_tuning_applies_only_to_selected_model_and_context(self):
        desktop_depth=llm.resolve_profile('desktop','3.8_27b-q3kxl')['mtp_depth']
        tuning={'IQ4_XS':{'65536':{'settings':{'mtp_depth':4,'threads':6}}}}
        with patch.dict(llm.MANIFEST['profiles']['legtop'],context_tuning=tuning):
            tuned=llm.resolve_profile('legtop','flash-iq4',context=65536)
            self.assertEqual((tuned['mtp_depth'],tuned['threads']), (4,6))
            self.assertEqual(llm.resolve_profile('legtop','flash-iq4',context=131072)['mtp_depth'],3)
            self.assertEqual(llm.resolve_profile('desktop','3.8_27b-q3kxl')['mtp_depth'],desktop_depth)
            tuning['IQ4_XS']['65536']['settings']['context']=1
            with self.assertRaisesRegex(ValueError,'Unsupported context tuning'):
                llm.resolve_profile('legtop','flash-iq4',context=65536)

    def test_prefill_workspace_budget_is_scoped_to_the_selected_context(self):
        tuning={'IQ4_XS':{'196608':{'settings':{'prefill_ram_mib':{'legion':2816}}}}}
        with patch.dict(llm.MANIFEST['profiles']['legtop'],context_tuning=tuning):
            self.assertEqual(llm.resolve_profile('legtop','flash-iq4',context=196608)['prefill_ram_mib'],{'legion':2816})
            self.assertNotIn('prefill_ram_mib',llm.resolve_profile('legtop','flash-iq4',context=65536))
            tuning['IQ4_XS']['196608']['settings']['prefill_ram_mib']={'legion':-1}
            with self.assertRaisesRegex(ValueError,'Prefill RAM budgets'):
                llm.resolve_profile('legtop','flash-iq4',context=196608)

    def test_cuda_preflight_rejects_cached_smi_success_without_cuda_device(self):
        for state in ({'init':100,'enumerate':None,'devices':0},
                      {'init':0,'enumerate':0,'devices':0}):
            with self.subTest(state=state), patch.object(llm.subprocess,'run',return_value=
                    subprocess.CompletedProcess([],0,json.dumps(state),'')):
                with self.assertRaisesRegex(RuntimeError,'CUDA GPU is unavailable'):
                    llm.check_cuda_device()
        with patch.object(llm.subprocess,'run',return_value=subprocess.CompletedProcess(
                [],0,json.dumps({'init':0,'enumerate':0,'devices':1}),'')):
            self.assertIsNone(llm.check_cuda_device())

    def test_explicit_models_and_cut(self):
        for mode, model, context in [('desktop','UD_IQ3_XXS',131072),('legion','UD_IQ2_XS',131072),('legtop','IQ4_XS',llm.MANIFEST['profiles']['legtop']['contexts']['IQ4_XS'])]:
            with self.subTest(mode=mode):
                result = llm.resolve_profile(mode,model)
                self.assertEqual((result['model'],result['context']), (model,context))
                self.assertEqual(llm.resolve_profile(mode,model,cut=llm.tokens('10k'))['context'],context-10240)

    def test_standalone_flash_has_no_peer_or_rpc(self):
        for host,device in [('desktop','Vulkan0'),('legion','CUDA0')]:
            with self.subTest(host=host):
                profile=standalone_flash_fixture(host)
                self.assertTrue(profile['single_host'])
                self.assertEqual(profile['context'],131072)
                self.assertEqual(profile['server_host'],host)
                self.assertEqual(profile['reserve_vram_mib'],{'desktop':896,'legion':256}[host])
                args=llm.server_command(profile)
                self.assertNotIn('--rpc',args)
                self.assertNotIn('--tensor-split',args)
                self.assertEqual(args[args.index('--device')+1],device)
                self.assertEqual(args[args.index('--spec-draft-device')+1],device)
                self.assertEqual(args[args.index('--spec-draft-n-max')+1],str(profile['mtp_depth']))
                self.assertIn('00001-of-00003.gguf',args[args.index('--model')+1])
                self.assertIn('=CPU',args[args.index('--override-tensor')+1])
                self.assertEqual(llm.flash_profiles().environment('server',profile)['GGML_RPC_STAGE'],'0')
                with self.assertRaises(ValueError):llm.resolve_profile(host,profile['choice'],context=profile['ceiling']+256)

    def test_standalone_quant_options_keep_distinct_names_and_contexts(self):
        spec=llm.MANIFEST['profiles']['desktop']
        with patch.dict(spec,contexts={**spec['contexts'],'FLASH_IQ2':51200},
                        context_presets={**spec['context_presets'],'FLASH_IQ2':[51200]},
                        flash_options={'FLASH_IQ2':{'quant':'IQ2_XS','gpu_expert_layers':7}}), \
             patch.dict(llm.MODEL_NAMES['desktop'],FLASH_IQ2='flash-iq2'):
            profile=llm.resolve_profile('desktop','flash-iq2')
            self.assertEqual(profile['model'],'IQ2_XS')
            self.assertEqual(llm.model_label(profile),'flash-iq2')
            self.assertEqual(llm.context_presets(profile),(51200,))
            command=llm.server_command(profile)
            self.assertIn('/UD-IQ2_XS/',command[command.index('--model')+1])
            self.assertNotIn('--rpc',command)

    def test_standalone_partial_experts_keep_up_projection_on_gpu(self):
        import re
        profile=standalone_flash_fixture('legion')
        profile['placement']={'gpu_expert_layers':4,'cpu_expert_down_layers':[44]}
        args=llm.server_command(profile)
        rules=[entry.rsplit('=',1) for entry in args[args.index('--override-tensor')+1].split(',')]
        target=lambda name:next((value for pattern,value in rules if re.search(pattern,name)),None)
        self.assertEqual(target('blk.44.ffn_down_exps.weight'),'CPU')
        self.assertIsNone(target('blk.44.ffn_gate_up_exps.weight'))
        self.assertIsNone(target('blk.44.attn_qkv.weight'))
        self.assertEqual(target('blk.43.ffn_gate_up_exps.weight'),'CPU')
        profile['placement']['cpu_expert_down_layers']=[43]
        with self.assertRaisesRegex(ValueError,'Standalone expert-down'):
            llm.server_command(profile)

    def test_mtp_experiment_overrides_reach_each_engine(self):
        for mode, model in [('legtop','flash-iq4'), ('desktop','flash-q2'),
                            ('legion','flash-iq1'), ('legtop','3.8_27b-q6')]:
            with self.subTest(mode=mode, model=model):
                profile=standalone_flash_fixture(mode) if model.startswith('flash') and mode!='legtop' else llm.resolve_profile(mode,model)
                profile.update(mtp_depth=5,mtp_p_min=0.3,threads=6,threads_batch=10,draft_cache='f16',batch=384,microbatch=128)
                command=llm.server_command(profile)
                self.assertEqual(command[command.index('--spec-draft-n-max')+1], '5')
                self.assertEqual(command[command.index('--spec-draft-p-min')+1], '0.3')
                self.assertEqual(command[command.index('--threads')+1], '6')
                self.assertEqual(command[command.index('--threads-batch')+1], '10')
                self.assertEqual(command[command.index('--batch-size')+1], '384')
                self.assertEqual(command[command.index('--ubatch-size')+1], '128')
                self.assertEqual(command[command.index('--cache-type-k-draft')+1], 'f16')
                self.assertEqual(command[command.index('--cache-type-v-draft')+1], 'f16')

    def test_flash_transfer_rejects_corruption_and_unexpected_paths(self):
        from types import SimpleNamespace
        f=llm.flash_profiles()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            trial=SimpleNamespace(ROOT=root,MODEL_REVISION='pin',MODEL_REPOSITORY='repo',
                MODEL_SHARDS={'Q2_0':3},model_manifest=lambda quant:root/'manifest.json')
            names=[f'UD-Q2_0/Qwen3.8-Flash-Next-UD-Q2_0-{i:05}-of-00003.gguf' for i in range(1,4)]
            names.append('MTP/mtp-Qwen3.8-Flash-Next-shared-Q4_K_M.gguf')
            entries=[]
            for name in names:
                path=root/'models'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'weight')
                entries.append({'rfilename':name,'size':6,'lfs':{'sha256':hashlib.sha256(b'weight').hexdigest()}})
            manifest={'repo':'repo','revision':'pin','files':entries}
            with patch.object(f,'trial',return_value=trial):
                self.assertTrue(f.verify_transferred_model({'model':'Q2_0'},manifest))
                self.assertTrue((root/'manifest.json').exists())
                (root/'models'/names[0]).write_bytes(b'broken')
                with self.assertRaisesRegex(RuntimeError,'checksum'):
                    f.verify_transferred_model({'model':'Q2_0'},manifest)
                bad=json.loads(json.dumps(manifest));bad['files'][0]['rfilename']='../outside.gguf'
                with self.assertRaisesRegex(RuntimeError,'paths'):
                    f.verify_transferred_model({'model':'Q2_0'},bad)

    def test_gpu_telemetry_is_optional_and_names_clock_limits(self):
        fixture=subprocess.CompletedProcess([],0,'P4, 232, 9001, 47, 7.1, 0x00000400\n','')
        with patch.object(llm.shutil,'which',return_value='/usr/bin/nvidia-smi'), patch.object(llm.subprocess,'run',return_value=fixture):
            self.assertEqual(llm.nvidia_telemetry()['active_limits'],['reliability'])
        with patch.object(llm.shutil,'which',return_value=None):
            self.assertIsNone(llm.nvidia_telemetry())
        with patch.object(llm.shutil,'which',return_value='/usr/bin/nvidia-smi'), patch.object(llm.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','unsupported')):
            self.assertIsNone(llm.nvidia_telemetry())

    def test_excluded_models(self):
        for mode, model in [('desktop','IQ3_XS'),('desktop','UD_IQ2_XS'),('legion','IQ3_XXS'),('legion','UD_Q3_K_XL'),('legtop','IQ3_S')]:
            with self.subTest(mode=mode,model=model), self.assertRaises(ValueError):
                llm.resolve_profile(mode,model)

    def test_invalid_cut(self):
        for cut in (-1,1,131072,99999999):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                llm.resolve_profile('legion','UD_IQ2_XS',cut=cut)

    def test_gpu_and_context_flags(self):
        profile = llm.resolve_profile('legtop','IQ4_XS',context=131072)
        profile.update(mtp_depth=6,batch=512,microbatch=256,
                       placement={'gpu_expert_layers':[5,5],'local_expert_layers':[47]})
        args = llm.server_command(profile)
        for flag, value in {'--ctx-size':'131072','--fit':'off','--n-gpu-layers':'99',
                            '--tensor-split':'25,24,0','--spec-draft-n-max':'6',
                            '--cache-type-k':'q8_0','--cache-type-v':'q8_0',
                            '--batch-size':'512','--ubatch-size':'256'}.items():
            self.assertEqual(args[args.index(flag)+1],value)
        self.assertNotIn('--mmproj',args)
        self.assertIn('--model-draft',args)

    def test_ngram_drafting_joins_or_replaces_mtp(self):
        profile=llm.resolve_profile('legion','3.8_27b-iq2xs-128k')
        for depth,kinds in ((0,'ngram-mod'),(3,'draft-mtp,ngram-mod')):
            with self.subTest(depth=depth):
                args=llm.server_command({**profile,'mtp_depth':depth,'ngram':'ngram-mod'})
                self.assertEqual(args.count('--spec-type'),1)
                self.assertEqual(args[args.index('--spec-type')+1],kinds)
                self.assertEqual('--spec-draft-n-max' in args,bool(depth))
        with self.assertRaises(ValueError):llm.server_command({**profile,'ngram':'draft-eagle3'})

    def test_standalone_small_hosts_run_alone(self):
        deck=llm.server_command(llm.resolve_profile('deck','3.5_9b-128k'))
        self.assertEqual(deck[deck.index('--device')+1],'Vulkan0')
        self.assertEqual(deck[deck.index('--n-gpu-layers')+1],'99')
        mac=llm.server_command(llm.resolve_profile('macbook','3.5_4b-64k'))
        # The MacBook runs on its Iris Plus 640 (Vulkan): faster than its 2 cores at both prefill and decode.
        self.assertEqual(mac[mac.index('--n-gpu-layers')+1],'99')
        self.assertEqual(mac[mac.index('--device')+1],'Vulkan0')
        # The Deck drafts with its MTP head (with a 12 GiB GTT ceiling a Q8 cache fits 128K); the MacBook is faster without.
        self.assertEqual(deck[deck.index('--spec-type')+1],'draft-mtp')
        self.assertEqual((deck[deck.index('--cache-type-k')+1],deck[deck.index('--cache-type-v')+1]),('q8_0','q8_0'))
        # Its 27B has no MTP head: n-gram lookup is its only drafting (MTP plus n-gram broke the 9B's output there).
        dense=llm.server_command(llm.resolve_profile('deck','3.8_27b-iq2xs-128k'))
        self.assertEqual(dense[dense.index('--spec-type')+1],'ngram-mod')
        self.assertNotIn('ngram',deck[deck.index('--spec-type')+1])
        self.assertNotIn('--spec-type',mac)
        for args in (deck,mac):
            self.assertNotIn('--chat-template-kwargs',args)
            self.assertNotIn('--rpc',args)
        self.assertEqual(llm.resolve_profile('deck','3.5_9b-128k')['server_host'],'deck')
        dense=llm.server_command(llm.resolve_profile('desktop','3.8_27b-q3kxl-64k'))
        self.assertIn('--spec-type',dense);self.assertIn('--chat-template-kwargs',dense)
        # The 27B keeps its template setting whichever repository its file comes from.
        unsloth=llm.server_command(llm.resolve_profile('legtop','3.8_27b-q6-128k'))
        self.assertIn('--chat-template-kwargs',unsloth)

    def test_qwen4_runs_on_upstream_llama_cpp_across_both_gpus(self):
        profile=llm.resolve_profile('legtop','4_35b-q4kxl-128k')
        self.assertNotIn('engine',profile)
        self.assertEqual((profile['server_host'],profile['context'],profile['mtp_depth'],profile['tensor_split']),('desktop',131072,2,'45,55'))
        self.assertEqual([part['file'][-19:] for part in llm.model_files(profile)],['00001-of-00002.gguf','00002-of-00002.gguf'])
        args=llm.server_command(profile)
        self.assertEqual(args[args.index('--model')+1],str(llm.model_path(profile)))
        self.assertIn('per_layer_token_embd=CPU',args[args.index('--override-tensor')+1])
        self.assertEqual(args[args.index('--device')+1],'RPC0,Vulkan0')
        self.assertEqual(args[args.index('--spec-type')+1],'draft-mtp,ngram-mod')
        # Its template has its own effort names; the 27B's setting is not applied.
        self.assertNotIn('--chat-template-kwargs',args)
        with self.assertRaisesRegex(ValueError,'plain name'):
            llm.server_command({**profile,'cpu_tensors':['blk.*=CUDA0']})

    def test_qwen4_on_one_gpu_keeps_the_first_layers_experts_in_ram(self):
        for mode,device,layers in (('desktop','Vulkan0',23),('legion','CUDA0',41)):
            with self.subTest(mode=mode):
                profile=llm.resolve_profile(mode,'4_35b-q4kxl-128k')
                self.assertEqual((profile['server_host'],profile['context'],profile['mtp_depth']),(mode,131072,2))
                args=llm.server_command(profile)
                self.assertEqual(args[args.index('--device')+1],device)
                self.assertNotIn('--rpc',args)
                self.assertEqual(args[args.index('--n-cpu-moe')+1],str(layers))
                self.assertIn('per_layer_token_embd=CPU',args[args.index('--override-tensor')+1])
        self.assertNotIn('--n-cpu-moe',llm.server_command(llm.resolve_profile('legtop','4_35b-q4kxl-128k')))
        # Legion keeps every expert in RAM and its most used ones in a GPU cache; the desktop has none.
        legion=llm.server_command(llm.resolve_profile('legion','4_35b-q4kxl-128k'))
        self.assertEqual(legion[legion.index('--moe-cache-mib')+1],'6000')
        self.assertNotIn('--moe-cache-mib',llm.server_command(llm.resolve_profile('desktop','4_35b-q4kxl-128k')))
        for wrong in (0,-5,'6000',True):
            with self.subTest(cache=wrong), self.assertRaisesRegex(ValueError,'moe_cache_mib'):
                llm.server_command({**profile,'moe_cache_mib':wrong})
        with self.assertRaisesRegex(ValueError,'moe_cache_mib'):
            llm.server_command({**profile,'cpu_moe_layers':0,'moe_cache_mib':6000})
        for wrong in (-1,42,'23',True):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError,'cpu_moe_layers'):
                llm.server_command({**profile,'cpu_moe_layers':wrong})

    def test_each_host_lists_only_its_own_presets(self):
        for mode,(host,cable) in TARGETS.items():
            with self.subTest(mode=mode), on_host(host,cable):
                self.assertEqual(llm.visible_modes(host),[mode])
                self.assertEqual({row['mode'] for rows in llm.profile_groups() for row in rows},{mode})
                self.assertEqual({row['name'] for rows in llm.profile_groups() for row in rows},set(llm.named_presets(mode)))
        # Legion never offers the dual-machine presets, cable or not.
        with on_host('legion',True):self.assertEqual(llm.visible_modes('legion'),['legion'])

    def test_legion_cable_is_the_carrier_of_the_link_address(self):
        from types import SimpleNamespace
        addresses=json.dumps([{'ifname':'wlan0','addr_info':[{'local':'192.168.2.12'}]},
                              {'ifname':'enp16s0','addr_info':[{'local':llm.MANIFEST['hosts']['desktop']['address']}]}])
        for carrier,plugged in (('1\n',True),('0\n',False)):
            with self.subTest(carrier=carrier), patch.object(llm.subprocess,'run',return_value=SimpleNamespace(stdout=addresses)), \
                 patch.object(llm.Path,'read_text',lambda path,*a,**k:carrier if str(path)=='/sys/class/net/enp16s0/carrier' else ''):
                self.assertEqual(llm.legion_cable(),plugged)
        # Unplugged, NetworkManager drops the address: no interface holds it.
        with patch.object(llm.subprocess,'run',return_value=SimpleNamespace(stdout='[{"ifname":"wlan0","addr_info":[]}]')):
            self.assertFalse(llm.legion_cable())

    def test_unified_memory_host_is_checked_against_ram_not_vram(self):
        for available,accepted in ((9000,True),(1100,True),(900,False)):
            with self.subTest(available=available):
                saves=[]
                class FakeHost:
                    def __init__(self,name):self.name=name
                    @contextlib.contextmanager
                    def lock(self):yield
                    def call(self,action,data=None,timeout=60):
                        if action=='save':saves.append(self.name)
                        if action=='state':return None
                        if action=='ready':return {'health':{'status':'ok'},'memory':{}}
                        if action=='status':return {'memory':{}}
                        if action=='ram':return {'available_mib':available}
                        return True
                profile=llm.resolve_profile('deck','3.5_9b-128k')
                with patch.object(llm,'Host',FakeHost),patch.object(llm,'local_host',return_value='deck'), \
                     patch.object(llm,'agent',return_value=None), \
                     patch.object(llm,'api',side_effect=lambda path: {'status':'ok'} if path=='/health' else
                                  {'default_generation_settings':{'n_ctx':profile['context']}}):
                    if accepted:
                        llm.run_start(profile);self.assertEqual(saves,['deck'])
                    else:
                        with self.assertRaisesRegex(RuntimeError,'insufficient application RAM'):llm.run_start(profile)

    def test_dry_run_has_no_side_effects(self):
        code,out,err=run_cli('start','3.8_27b-q2kxl-64k','--dry-run',target='legion')
        self.assertEqual(code,0,err);self.assertEqual(json.loads(out)['profile']['context'],65536)

    def test_cli_requires_a_full_preset_without_machine_defaults(self):
        for arguments in ([],['desktop'],['legion'],['legtop']):
            with self.subTest(arguments=arguments):
                result=subprocess.run(['python3',str(MODULE),'start',*arguments,'--dry-run'],capture_output=True,text=True)
                self.assertEqual(result.returncode,2,result.stdout+result.stderr)
                self.assertIn('required' if not arguments else 'Unknown preset',result.stderr)

    def test_context_limits_and_aliases(self):
        self.assertEqual(llm.resolve_profile('legtop','IQ4_XS')['mode'], 'legtop')
        with self.assertRaisesRegex(ValueError, 'Unknown profile: dual'):
            llm.resolve_profile('dual')
        rejected = subprocess.run(['python3', str(MODULE), 'start', 'dual', '--dry-run'], capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn('Unknown preset', rejected.stderr)
        self.assertEqual(llm.resolve_profile('legtop', 'iq4xs', context=51200)['context'], 51200)
        with self.assertRaises(ValueError):llm.resolve_profile('legtop','IQ4_XS', context=262400)
        with self.assertRaises(ValueError):llm.resolve_profile('legtop','IQ4_XS', cut=256, context=51200)
        with self.assertRaises(ValueError):llm.resolve_profile('legtop','Q4_K_XL')

    def test_cli_accepts_only_context_presets(self):
        self.assertEqual(llm.context_presets(llm.resolve_profile('legtop','flash-iq4')), (196608,))
        self.assertEqual(llm.context_presets(llm.resolve_profile('legtop','3.8_27b-q6')), (131072,))
        self.assertEqual(llm.context_presets(llm.resolve_profile('legion','3.8_27b-iq2xs')), (131072,))
        for arguments in (['--context','128k'],['--context','50%'],['--context','4096'],['--cut-ctx','10k']):
            result=subprocess.run(['python3',str(MODULE),'start','legtop',*arguments,'--dry-run'],capture_output=True,text=True)
            self.assertEqual(result.returncode,2,result.stdout+result.stderr)
        code,out,err=run_cli('start','flash-iq4-192k','--dry-run',target='legtop')
        self.assertEqual(code,0,err);self.assertEqual(json.loads(out)['profile']['context'],196608)
        result=subprocess.run(['python3',str(MODULE),'start','--help'],capture_output=True,text=True,check=True)
        self.assertNotIn('--context',result.stdout)
        self.assertNotIn('--model',result.stdout)

    def test_named_presets_select_exact_model_context_and_settings(self):
        for mode in llm.MANIFEST['profiles']:
            for name,(key,size) in llm.named_presets(mode).items():
                with self.subTest(mode=mode,name=name):
                    expected=llm.resolve_profile(mode,key,context=size)
                    self.assertEqual(llm.resolve_profile(mode,name),expected)
                    self.assertEqual(llm.resolve_profile(mode,name.upper()),expected)
                    self.assertEqual(llm.resolve_profile(mode,name[:-1]),expected)
                    self.assertEqual(llm.preset_label(expected),name)
                    with on_host(*TARGETS[mode]):
                        self.assertEqual(llm.start_profile(name),expected)
                        self.assertEqual(llm.start_profile(name.upper()),expected)
                        self.assertEqual(llm.start_profile(name[:-1]),expected)
            self.assertNotIn('default_model',llm.MANIFEST['profiles'][mode])
            with on_host(*TARGETS[mode]), self.assertRaises(llm.argparse.ArgumentTypeError):llm.start_profile(mode)
            with self.assertRaisesRegex(ValueError,'preset is required'):llm.resolve_profile(mode)
        # Only the target the machine offers now; the old host-prefixed names are gone.
        for target,name in [('desktop','dual'),('desktop','flash-iq4-64k'),('legtop','3.8_27b-iq3xs-112k'),
                            ('legion','3.8_27b-iq3xs-112k'),('legion','3.8_27b-q6-46k'),('deck','3.5_4b-16k'),
                            ('desktop','desktop-27b-iq3xs-112k'),('legtop','flash-q4-200k'),
                            ('legtop','flash-iq4-64k'),('legtop','3.8_27b-q6-46k'),('desktop','27b-iq3xs-112k'),('deck','qwen-4b-64k')]:
            with self.subTest(target=target,name=name),on_host(*TARGETS[target]),self.assertRaises(llm.argparse.ArgumentTypeError):
                llm.start_profile(name)
        self.assertEqual(llm.resolve_profile('desktop','3.8_27b-q3kxl-64k')['mtp_depth'],2)
        self.assertEqual(llm.resolve_profile('legion','3.8_27b-iq2xs-128k')['mtp_depth'],0)
        for name in ['3.8_27b-iq3xs-112k','3.8_27b-iq4-42k','flash-q2-256k','3.8_27b-q3kxl-4096','flash-iq4-64k']:
            with self.subTest(name=name),self.assertRaises(ValueError):llm.resolve_profile('desktop',name)
        with self.assertRaises(ValueError):llm.resolve_profile('desktop','3.8_27b-q3kxl-64k',context=131072)
        with self.assertRaises(ValueError):llm.resolve_profile('desktop','3.8_27b-q3kxl-64k',cut=256)

    def test_named_presets_work_in_cli_and_reject_context_override(self):
        code,out,err=run_cli('start','3.8_27b-q3kxl-64k','--dry-run')
        p=json.loads(out)['profile'];self.assertEqual((p['model'],p['context'],p['mtp_depth']),('UD_Q3_K_XL',65536,2))
        code,out,err=run_cli('start','3.8_27b-q3kxl-64k','--context','112k','--dry-run')
        self.assertEqual(code,2);self.assertIn('unrecognized arguments: --context',err)
        code,out,err=run_cli('start','3.8_27b-q3kxl-64k','--model','3.8_27b-q3kxl-64k','--dry-run')
        self.assertEqual(code,2);self.assertIn('unrecognized arguments: --model',err)

    def test_quant_names_select_the_correct_model_family(self):
        desktop=llm.resolve_profile('desktop', 'UD_Q3_K_XL')
        flash=llm.resolve_profile('legtop', 'IQ4_XS')
        self.assertNotIn('engine', desktop)
        self.assertEqual(flash['engine'], 'flash-next')
        self.assertIn('Qwen3.8-Flash-Next', flash['repository'])
        old=llm.resolve_profile('legtop', '27B')
        self.assertEqual(old['model'], 'UD-Q6_K')
        self.assertIn('Qwen3.8-27B', old['repository'])
        self.assertNotIn('engine', old)

    def test_friendly_names_preserve_model_family(self):
        for mode, names in llm.MODEL_NAMES.items():
            enabled=set(llm.MANIFEST['profiles'][mode]['contexts'])
            self.assertLessEqual(enabled,set(names))
            for quant, name in names.items():
                with self.subTest(mode=mode, name=name):
                    if quant not in enabled:
                        with self.assertRaises(ValueError):llm.resolve_profile(mode,name)
                        continue
                    friendly = llm.resolve_profile(mode, name)
                    self.assertEqual(friendly, llm.resolve_profile(mode, quant))
                    self.assertEqual(llm.resolve_profile(mode, name.upper()), friendly)
                    self.assertEqual(llm.model_label(friendly), name)
        for mode, name in [('desktop','flash-iq4'), ('legion','flash-q4'),
                           ('legtop','3.8_27b-iq4'), ('legtop','flash-q2')]:
            with self.subTest(mode=mode, name=name), self.assertRaises(ValueError):
                llm.resolve_profile(mode, name)
        code, out, err = run_cli('start', 'flash-iq4-192k', '--dry-run', target='legtop')
        profile = json.loads(out)['profile']
        self.assertEqual((profile['model'], profile['context']), ('IQ4_XS', 196608))
        self.assertNotIn('flash-q2', run_cli('profiles', target='desktop')[1])
        listing = run_cli('profiles', target='legtop')[1]
        self.assertNotIn('legtop:\n', listing)
        self.assertNotIn('desktop:\n', listing)
        self.assertNotIn('legion:\n', listing)
        self.assertNotIn('default', listing)
        for line in listing.splitlines():
            if line.startswith('  ') and line.split()[0]!='tok/s':
                self.assertNotIn('contexts:',line)
                self.assertNotIn('Qwen3.8',line)
                self.assertRegex(line,r'^  (?:~\d+|\?) +\S+-\d+(?:\.\d+)?k +[1-9]$')
        self.assertRegex(listing,r'flash-iq4-192k +5')
        self.assertRegex(listing,r'3.8_27b-q6-128k +2')

    def test_flash_placement_releases_remote_ram_without_moving_attention(self):
        import re
        profile=llm.resolve_profile('legtop','flash-iq4')
        profile['placement']={'gpu_expert_layers':[6,6],'local_expert_layers':[47]}
        args=llm.server_command(profile)
        self.assertEqual(args[args.index('--port')+1], '8080')
        self.assertEqual(args[args.index('--alias')+1], 'qwen-desktop-legion')
        rules=[entry.rsplit('=',1) for entry in args[args.index('--override-tensor')+1].split(',')]
        target=lambda name:next((value for pattern,value in rules if re.search(pattern,name)),None)
        self.assertEqual(target('blk.47.ffn_down_exps.weight'), 'CPU')
        self.assertIsNone(target('blk.47.attn_qkv.weight'))
        self.assertEqual(profile['reserve_vram_mib'],896)
        self.assertEqual(profile['reserve_ram_mib'],3072)

    def test_cpu_experts_can_move_to_legion_without_moving_attention(self):
        import re
        profile=llm.resolve_profile('legtop','flash-iq4',context=65536)
        profile['placement']={**profile['placement'],'remote_expert_layers':[0,1,2]}
        args=llm.server_command(profile)
        rules=[entry.rsplit('=',1) for entry in args[args.index('--override-tensor')+1].split(',')]
        target=lambda name:next((value for pattern,value in rules if re.search(pattern,name)),None)
        self.assertEqual(target('blk.0.ffn_down_exps.weight'),'RPC1[10.42.0.2:50053]')
        self.assertIsNone(target('blk.0.attn_qkv.weight'))

    def test_cpu_down_projections_can_change_host_without_moving_gate_up(self):
        import re
        profile=llm.resolve_profile('legtop','flash-iq4',context=65536)
        profile['placement']={'gpu_expert_layers':[6,6],'cpu_expert_down_layers':[19,29,30],
                              'local_expert_down_layers':[29],'remote_expert_down_layers':[19]}
        args=llm.server_command(profile)
        rules=[entry.rsplit('=',1) for entry in args[args.index('--override-tensor')+1].split(',')]
        target=lambda name:next((value for pattern,value in rules if re.search(pattern,name)),None)
        self.assertEqual(target('blk.29.ffn_down_exps.weight'),'CPU')
        self.assertEqual(target('blk.19.ffn_down_exps.weight'),'RPC1[10.42.0.2:50053]')
        self.assertEqual(target('blk.30.ffn_down_exps.weight'),'RPC1[10.42.0.2:50053]')
        self.assertIsNone(target('blk.29.ffn_gate_up_exps.weight'))
        self.assertIsNone(target('blk.19.attn_qkv.weight'))
        profile['placement']['local_expert_down_layers']=[31]
        with self.assertRaisesRegex(ValueError,'Expert-down host overrides'):
            llm.server_command(profile)

    def test_flash_layer_boundary_changes_gpu_and_cpu_ownership_together(self):
        import re
        profile=llm.resolve_profile('legtop','flash-iq4',context=65536)
        profile['placement']={'layer_boundary':27,'gpu_expert_layers':[6,6],
                              'cpu_expert_down_layers':[26,29],'local_expert_down_layers':[29]}
        args=llm.server_command(profile)
        self.assertEqual(args[args.index('--tensor-split')+1],'27,22,0')
        rules=[entry.rsplit('=',1) for entry in args[args.index('--override-tensor')+1].split(',')]
        target=lambda name:next((value for pattern,value in rules if re.search(pattern,name)),None)
        self.assertEqual(target('blk.20.ffn_gate_up_exps.weight'),'CPU')
        self.assertIsNone(target('blk.21.ffn_gate_up_exps.weight'))
        self.assertEqual(target('blk.33.ffn_gate_up_exps.weight'),'RPC1[10.42.0.2:50053]')
        self.assertEqual(target('blk.26.ffn_down_exps.weight'),'CPU')
        self.assertEqual(target('blk.29.ffn_down_exps.weight'),'CPU')
        profile['placement']['layer_boundary']=48
        with self.assertRaisesRegex(ValueError,'Flash layer boundary'):
            llm.server_command(profile)

    def test_dense_context_can_select_its_own_gpu_split(self):
        tuning={'27B':{'131072':{'settings':{'tensor_split':'45,55'}}}}
        with patch.dict(llm.MANIFEST['profiles']['legtop'],context_tuning=tuning):
            args=llm.server_command(llm.resolve_profile('legtop','3.8_27b-q6'))
            self.assertEqual(args[args.index('--tensor-split')+1],'45,55')
            tuning['27B']['131072']['settings']['tensor_split']='nan,55'
            with self.assertRaisesRegex(ValueError,'Dense tensor split'):
                llm.resolve_profile('legtop','3.8_27b-q6')


class ModelFilesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.root = root
        for name, value in [('ROOT',root/'control'),('ENGINE',root/'engine')]:
            p = patch.object(llm,name,value);p.start();self.addCleanup(p.stop)
        self.contents = b'GGUF-test-data-not-a-real-model'
        self.model = {'file':'fixture.gguf','bytes':len(self.contents),'sha256':hashlib.sha256(self.contents).hexdigest(),'revision':'0'*40}
        self.path = llm.model_path(self.model)
        self.path.parent.mkdir(parents=True)

    def test_existing_verified_file_does_not_download(self):
        self.path.write_bytes(self.contents)
        with patch.object(llm.subprocess,'run') as run:
            self.assertEqual(llm.prepare_model(self.model),str(self.path))
            run.assert_not_called()

    def test_corruption_invalidates_receipt_and_is_not_overwritten(self):
        self.path.write_bytes(self.contents)
        self.assertTrue(llm.verified(self.path,self.model))
        self.path.write_bytes(b'x'*len(self.contents))
        self.assertFalse(llm.verified(self.path,self.model))
        with self.assertRaisesRegex(RuntimeError,'not deleted'):
            llm.prepare_model(self.model)
        self.assertTrue(self.path.exists())

    def test_interrupted_download_resumes_and_checks_hash(self):
        partial = self.path.with_suffix('.gguf.partial')
        def interrupted(args, **kwargs):
            partial.write_bytes(self.contents[:8])
            raise subprocess.CalledProcessError(18,args)
        with patch.object(llm.subprocess,'run',side_effect=interrupted), self.assertRaises(subprocess.CalledProcessError):
            llm.prepare_model(self.model)
        self.assertFalse(self.path.exists())
        def resume(args, **kwargs):
            self.assertEqual(partial.read_bytes(),self.contents[:8])
            self.assertIn('--continue-at',args)
            self.assertIn('/resolve/'+'0'*40+'/',args[-1])
            partial.write_bytes(self.contents)
        with patch.object(llm.subprocess,'run',side_effect=resume):
            llm.prepare_model(self.model)
        self.assertEqual(self.path.read_bytes(),self.contents)
        self.assertFalse(partial.exists())

    def test_bad_download_never_installed(self):
        partial = self.path.with_suffix('.gguf.partial')
        def bad(args, **kwargs):
            partial.write_bytes(b'x'*len(self.contents))
        with patch.object(llm.subprocess,'run',side_effect=bad), self.assertRaisesRegex(RuntimeError,'Checksum mismatch'):
            llm.prepare_model(self.model)
        self.assertFalse(self.path.exists())
        self.assertTrue(partial.exists())

    def test_busy_host_says_what_it_is_doing(self):
        local=SimpleNamespace(name='macbook',local=True)
        self.assertIn('Another llm operation is active on macbook',llm.busy_message(local))
        with llm.long_task():
            llm.note_activity('Building the llama.cpp engine: step 111 of 536 (20 %)')
            message=llm.busy_message(local)
            self.assertIn('macbook is busy since',message)
            self.assertIn('step 111 of 536',message)
            # A remote host's note is on that host: the generic reason stays.
            self.assertIn('Another llm operation',llm.busy_message(SimpleNamespace(name='legion',local=False)))
        self.assertFalse(llm.activity_path().exists())

    def test_download_reports_its_percentage(self):
        import threading
        partial=self.path.with_suffix('.gguf.partial');partial.write_bytes(b'x'*512)
        done=threading.Event();seen=[]
        with patch.object(llm,'note_activity',side_effect=lambda message:(seen.append(message),done.set())):
            llm.follow_download(partial,1024,'fixture.gguf',done,interval=0.01)
        self.assertEqual(seen,['Downloading fixture.gguf: 50 % (0.0 of 0.0 GiB)'])

    def test_every_shard_is_downloaded_from_its_folder_and_verified(self):
        table = b'GGUF-ngram-table'
        model = {**self.model, 'file':'fixture-00001-of-00002.gguf', 'remote_dir':'UD-Q4_K_XL',
                 'shards':[{'file':'fixture-00002-of-00002.gguf','bytes':len(table),'sha256':hashlib.sha256(table).hexdigest()}]}
        first = llm.model_path(model);second = first.with_name('fixture-00002-of-00002.gguf')
        urls = []
        def fetch(args, **kwargs):
            urls.append(args[-1])
            Path(args[args.index('--output')+1]).write_bytes(self.contents if args[-1].endswith('00001-of-00002.gguf') else table)
        with patch.object(llm.subprocess,'run',side_effect=fetch):
            self.assertEqual(llm.prepare_model(model),str(first))
        self.assertEqual([url.split('/resolve/')[1] for url in urls],
                         ['0'*40+'/UD-Q4_K_XL/fixture-00001-of-00002.gguf','0'*40+'/UD-Q4_K_XL/fixture-00002-of-00002.gguf'])
        self.assertEqual(second.read_bytes(),table)
        second.write_bytes(b'x'*len(table))
        with patch.object(llm.subprocess,'run') as run, self.assertRaisesRegex(RuntimeError,'not deleted'):
            llm.prepare_model(model)
        run.assert_not_called()
        with self.assertRaisesRegex(ValueError,'shard'):
            llm.model_files({**model,'shards':[{**model['shards'][0],'revision':'1'*40}]})

    def test_disk_space_checked_before_network(self):
        with patch.object(llm.shutil,'disk_usage',return_value=type('Disk',(),{'free':0})()), patch.object(llm.subprocess,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'disk space'):
                llm.prepare_model(self.model)
            run.assert_not_called()



class DownloadIntegrationTests(unittest.TestCase):
    setUp = ModelFilesTests.setUp
    def test_real_http_resume_and_atomic_install(self):
        content = self.contents
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.headers.get('Range'))
                offset = int(self.headers.get('Range','bytes=0-').split('=')[1].split('-')[0])
                self.send_response(206 if offset else 200)
                if offset:
                    self.send_header('Content-Range',f'bytes {offset}-{len(content)-1}/{len(content)}')
                self.send_header('Content-Length',str(len(content)-offset))
                self.end_headers()
                self.wfile.write(content[offset:])
            def log_message(self,*args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread = threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.path.with_suffix('.gguf.partial').write_bytes(content[:8])
            with patch.object(llm,'model_url',return_value=f'http://127.0.0.1:{server.server_port}/fixture'):
                llm.prepare_model(self.model)
            self.assertEqual(requests,['bytes=8-'])
            self.assertEqual(self.path.read_bytes(),content)
        finally:
            server.shutdown();server.server_close();thread.join()


class ControllerTests(unittest.TestCase):
    def test_drm_counter_units(self):
        counters = llm.drm_counters("drm-total-vram:\t13906 MiB\ndrm-resident-vram:\t14239744 KiB\ndrm-total-gtt:\t1 GiB\ndrm-resident-gtt:\t0\n")
        self.assertEqual(counters['total-vram'],13906)
        self.assertEqual(counters['resident-vram'],13906)
        self.assertEqual(counters['total-gtt'],1024)
        self.assertEqual(counters['resident-gtt'],0)

    def test_current_kernel_memory_counter_names(self):
        value=llm.drm_counters('drm-memory-vram: 1048576 KiB\ndrm-resident-vram: 1048576 KiB\ndrm-memory-gtt: 65536 KiB\ndrm-resident-gtt: 32768 KiB\n')
        self.assertEqual(value['total-vram'],1024)
        self.assertEqual(value['total-gtt'],64)
        self.assertEqual(value['resident-gtt'],32)

    def test_installed_symlink_finds_adjacent_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory)/'llm'
            link.symlink_to(MODULE)
            # Any machine lists presets; an unknown one lists every target.
            result = subprocess.run(['python3',str(link),'profiles','--json'],capture_output=True,text=True,check=True)
            self.assertTrue(json.loads(result.stdout))

    def test_unmanaged_listener_rejected(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            self.assertTrue(llm.port_busy(listener.getsockname()[1]))
        with patch.object(llm,'check_engine'), patch.object(llm,'port_busy',return_value=True), patch.object(llm,'unit_state',return_value={'ActiveState':'inactive'}):
            with self.assertRaisesRegex(RuntimeError,'unmanaged process'):
                llm.agent('preflight',{'roles':['server']})

    def test_ready_reads_a_log_with_a_token_cut_mid_character(self):
        # llama.cpp truncates long token lists in its metadata dump without regard for UTF-8.
        with tempfile.TemporaryDirectory() as directory, patch.object(llm,'ROOT',Path(directory)), patch.object(llm,'local_host',return_value='macbook'), \
             patch.object(llm,'api',return_value={'status':'ok'}), patch.object(llm,'gpu_memory',return_value={}):
            root=Path(directory)
            (root/'server-process.json').write_text(json.dumps({'pid':1,'command':['llama-server']}))
            (root/'server.log').write_bytes('tokens = ["<｜start▁'.encode()[:-1]+b'...\nload_tensors: offloaded 33/33 layers to GPU\n')
            self.assertEqual(llm.agent('ready',{})['health'],{'status':'ok'})

    def test_stop_does_not_touch_inactive_or_foreign_processes(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(llm,'ROOT',Path(directory)), patch.object(llm,'unit_state',return_value={'ActiveState':'inactive'}), patch.object(llm.subprocess,'run') as run:
            llm.agent('stop',{})
            run.assert_not_called()

    def test_two_controllers_cannot_hold_the_same_host_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = MODULE.read_text().replace("ROOT = Path(os.environ.get('LLM_HOME', '/home/max/app/Local AI'))", f'ROOT = Path({str(root)!r})')
            script = root/'llm.py';script.write_text(source)
            (root/'profiles.json').write_text(MODULE.with_name('profiles.json').read_text())
            command = ['python3',str(script),'_lock','e30=']
            first = subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(first.stdout.readline().strip(),'LOCKED')
                second = subprocess.run(command,input='',capture_output=True,text=True,timeout=5)
                self.assertNotEqual(second.returncode,0)
            finally:
                first.stdin.close();first.wait(timeout=5);first.stdout.close()

    def test_failed_launch_stops_all_participants_and_does_not_publish_pi(self):
        calls = []
        class FakeHost:
            def __init__(self,name):self.name=name
            @contextlib.contextmanager
            def lock(self):yield
            def call(self,action,data=None,timeout=60):
                calls.append((self.name,action,data))
                if action=='state':return None
                if action=='gpu_idle':return {'status':'suspended','waited_s':0}
                if action=='idle':return True
                if action=='ready':return {'health':{'status':'loading'}}
                if action=='status':return {'processes':{'server':{'ActiveState':'failed'}}}
                if action=='log':return 'out of memory'
                return True
        with patch.object(llm,'Host',FakeHost), patch.object(llm,'local_host',return_value='desktop'), patch.object(llm,'agent',return_value=None), patch.object(llm.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'out of memory'):
                llm.run_start(llm.resolve_profile('legtop','IQ4_XS'))
        self.assertFalse(any(action=='save' for _,action,_ in calls))
        for name in ('desktop','legion'):
            self.assertGreaterEqual(sum(host==name and action=='stop' for host,action,_ in calls),2)

    def test_start_reserves_prefill_workspace_before_publishing_the_profile(self):
        calls=[]
        class FakeHost:
            def __init__(self,name):self.name=name
            @contextlib.contextmanager
            def lock(self):yield
            def call(self,action,data=None,timeout=60):
                calls.append((self.name,action))
                if action=='state':return None
                if action=='gpu_idle':return {'status':'active','waited_s':0}
                if action=='ready':return {'health':{'status':'ok'}}
                if action=='status':return {'memory':{self.name:{'free_mib':2048}}}
                if action=='ram':return {'available_mib':5500}
                return True
        profile=llm.resolve_profile('legtop','flash-iq4');profile['prefill_ram_mib']={'legion':2816}
        with patch.object(llm,'Host',FakeHost),patch.object(llm,'local_host',return_value='desktop'), \
             patch.object(llm,'agent',return_value=None),patch.object(llm.time,'sleep'), \
             patch.object(llm,'api',side_effect=lambda path: {'status':'ok'} if path=='/health' else
                          {'default_generation_settings':{'n_ctx':profile['context']}}):
            with self.assertRaisesRegex(RuntimeError,'5888 MiB needed including 2816 MiB'):
                llm.run_start(profile)
        self.assertFalse(any(action=='save' for _,action in calls))
        self.assertGreaterEqual(calls.count(('legion','stop')),2)

    def test_legion_download_failure_triggers_relay_without_placing_model_on_desktop(self):
        calls=[]
        class FakeHost:
            def __init__(self,name):self.name=name
            @contextlib.contextmanager
            def lock(self):yield
            def call(self,action,data=None,timeout=60):
                calls.append((self.name,action))
                if action=='state':return None
                if action=='prepare':raise subprocess.CalledProcessError(6,'curl')
                if action=='idle':raise RuntimeError('stop test after preparation')
                return True
        with patch.object(llm,'Host',FakeHost), patch.object(llm,'local_host',return_value='desktop'), patch.object(llm,'agent',return_value=None), patch.object(llm,'relay_model') as relay:
            with self.assertRaisesRegex(RuntimeError,'after preparation'):
                llm.run_start(llm.resolve_profile('legion','UD_IQ2_XS'))
            relay.assert_called_once()
        self.assertEqual([name for name,action in calls if action=='prepare'],['legion'])

    def test_installer_places_all_runtime_files(self):
        import step.na_setup_app_wrappers as wrappers
        writes=[]
        with patch.object(wrappers,'build_path',side_effect=lambda x:x), patch.object(wrappers,'write_file',side_effect=lambda p,t,mode:writes.append((p,t,mode))):
            wrappers.install_llm_wrapper()
        self.assertEqual({p for p,_,_ in writes},{'/usr/local/lib/x86-64-setup-llm/llm.py','/usr/local/lib/x86-64-setup-llm/profiles.json','/usr/local/lib/x86-64-setup-llm/engine_setup.py','/usr/local/lib/x86-64-setup-llm/README.md', *{'/usr/local/lib/x86-64-setup-llm/'+name for name in ['flash_profiles.py','flash_next_trial.py','stage_rpc/build.py','stage_rpc/ggml-stage-v1.patch','stage_rpc/smoke.cpp','stage_rpc/stage_codec_smoke.cpp','stage_rpc/vulkan_staging_smoke.cpp']}})


if __name__ == '__main__':
    unittest.main()

class PinnedModelTests(unittest.TestCase):
    def test_every_model_file_is_pinned_and_resolved_offline(self):
        for key,spec in llm.MANIFEST['models'].items():
            with self.subTest(model=key):
                self.assertRegex(spec['revision'],r'^[0-9a-f]{40}$')
                self.assertRegex(spec['sha256'],r'^[0-9a-f]{64}$')
                self.assertGreater(spec['bytes'],0)
        profile=llm.resolve_profile('desktop','UD_IQ3_XXS')
        with patch.object(llm.urllib.request,'urlopen') as request:
            self.assertEqual(llm.model_metadata(profile),profile)
            request.assert_not_called()
        self.assertIn('/unsloth/Qwen3.8-27B-GGUF/resolve/'+profile['revision']+'/',llm.model_url(profile))

    def test_an_unpinned_model_is_refused(self):
        profile={k:v for k,v in llm.resolve_profile('desktop','UD_IQ3_XXS').items() if k!='sha256'}
        with self.assertRaisesRegex(RuntimeError,'not pinned'):
            llm.model_metadata(profile)

class LegionPowerTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        self.profile_file=root/'platform_profile'; self.profile_file.write_text('balanced\n')
        adapter=root/'supplies/ADP0'; adapter.mkdir(parents=True)
        (adapter/'type').write_text('Mains\n'); self.online=adapter/'online'; self.online.write_text('1\n')
        for name,value in (('PLATFORM_PROFILE',self.profile_file),('POWER_SUPPLIES',root/'supplies'),
                           ('LEGION_POWER_STATE',root/'state.json')):
            patcher=patch.object(llm,name,value); patcher.start(); self.addCleanup(patcher.stop)
        patcher=patch.object(llm,'local_host',return_value='legion'); patcher.start(); self.addCleanup(patcher.stop)

    def mode(self):
        return self.profile_file.read_text().strip()

    def test_max_power_while_serving_then_the_previous_mode(self):
        self.assertTrue(llm.legion_max_power())
        self.assertEqual(self.mode(),'max-power')
        llm.restore_legion_power()
        self.assertEqual(self.mode(),'balanced')
        llm.restore_legion_power()
        self.assertEqual(self.mode(),'balanced')

    def test_a_mode_changed_meanwhile_is_kept(self):
        llm.legion_max_power()
        self.profile_file.write_text('quiet\n')
        llm.restore_legion_power()
        self.assertEqual(self.mode(),'quiet')

    def test_left_alone_on_battery_elsewhere_or_already_max(self):
        self.online.write_text('0\n')
        self.assertFalse(llm.legion_max_power()); self.assertEqual(self.mode(),'balanced')
        self.online.write_text('1\n')
        with patch.object(llm,'local_host',return_value='desktop'):
            self.assertFalse(llm.legion_max_power())
        self.profile_file.write_text('max-power\n')
        self.assertFalse(llm.legion_max_power())
        llm.restore_legion_power()
        self.assertEqual(self.mode(),'max-power')

    def test_a_profile_it_cannot_write_never_blocks_a_start(self):
        self.profile_file.chmod(0o444)
        self.addCleanup(self.profile_file.chmod,0o644)
        if os.access(self.profile_file,os.W_OK):
            self.skipTest('running as root')
        self.assertFalse(llm.legion_max_power())
        self.assertFalse(llm.LEGION_POWER_STATE.exists())


class UnslothLegtopTests(unittest.TestCase):
    def test_q6_is_explicit_legtop_option_with_separate_storage(self):
        spec=llm.resolve_profile('legtop','UD-Q6_K')
        self.assertEqual(spec['context'],131072)
        self.assertEqual(llm.resolve_profile('legtop','3.8_27b-q6')['context'],131072)
        self.assertEqual(spec['tensor_split'],'45,55')
        command=llm.server_command(spec)
        self.assertEqual(command[command.index('--ubatch-size')+1],'64')
        self.assertEqual(command[command.index('--batch-size')+1],'128')
        self.assertEqual(spec['repository'],'unsloth/Qwen3.8-27B-GGUF')
        self.assertEqual(llm.model_path(spec),llm.ENGINE/'qwen3.8-27b/Qwen3.8-27B-UD-Q6_K.gguf')
        self.assertIn('/unsloth/Qwen3.8-27B-GGUF/resolve/',llm.model_url(spec))
        with self.assertRaises(ValueError):llm.resolve_profile('legion','UD-Q6_K')

    def test_q6_disables_cuda_graphs_on_rpc_only_when_requested(self):
        for model, graphs in [('UD-Q6_K',False), ('UD-Q6_K',True), ('IQ4_XS',True)]:
            with self.subTest(model=model,graphs=graphs), patch.object(llm,'check_engine',return_value='/engine/rpc'), patch.object(llm,'start_unit') as start:
                profile=llm.resolve_profile('legtop',model);profile['cuda_graphs']=graphs
                llm.agent('launch',{'role':'rpc','profile':profile})
                self.assertEqual(start.call_args.kwargs['disable_cuda_graphs'],not graphs)

    def test_legtop_preparation_uses_legtop_profile_on_desktop(self):
        with patch.object(llm,'local_host',return_value='desktop'), patch.object(llm,'prepare_model',return_value='downloaded') as prepare:
            self.assertEqual(llm.agent('prepare',{'mode':'legtop','model':'UD-Q6_K'}),'downloaded')
            self.assertEqual(prepare.call_args.args[0]['model'],'UD-Q6_K')
