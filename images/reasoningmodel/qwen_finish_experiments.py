#!/usr/bin/env python3
"""Finish exploratory Qwen reward/scratchpad pilots and run a pre-specified fresh comparison."""
import argparse,csv,itertools,json,os,random,re,subprocess,threading,time
from collections import Counter,defaultdict
from datetime import datetime
from pathlib import Path
from urllib.request import ProxyHandler,build_opener

NAMES=['Alice','Bob','Carol','David']; MODEL='Qwen/Qwen3-4B'; SEED=74131

def stamp(): return datetime.now().astimezone().isoformat(timespec='milliseconds')
def readl(p):
    with p.open(encoding='utf-8') as f:return [json.loads(x) for x in f if x.strip()]
def jsonfile(p,obj):
    with p.open('x',encoding='utf-8') as f:json.dump(obj,f,indent=2)
def jsonlines(p,rows):
    with p.open('x',encoding='utf-8') as f:
        for x in rows:f.write(json.dumps(x)+'\n')
def battery():
    try:return subprocess.run(['pmset','-g','batt'],capture_output=True,text=True,check=False).stdout.strip()
    except FileNotFoundError:return 'unavailable'

def value(st,x):
    kind,a,b=st
    if kind=='knight':return x[a]
    if kind=='knave':return not x[a]
    if kind=='both_knights':return x[a] and x[b]
    if kind=='both_knaves':return not x[a] and not x[b]
    if kind=='same':return x[a]==x[b]
    if kind=='different':return x[a]!=x[b]
    if kind=='all_knights':return all(x)
    if kind=='at_least_one_knight':return any(x)
    if kind=='exactly_one_knight':return sum(x)==1
    raise ValueError('Unknown statement '+str(kind))
def contradictions(sts,x):return [i for i,s in enumerate(sts) if x[i]!=value(s,x)]
def solve(sts):return [x for x in itertools.product([False,True],repeat=len(sts)) if not contradictions(sts,x)]
def roles(x):return {NAMES[i]:('knight' if a else 'knave') for i,a in enumerate(x)}
def canonical(sts):
    n=len(sts); allx=list(itertools.product([False,True],repeat=n)); reps=[]
    for perm in itertools.permutations(range(n)):
        table=[]
        for y in allx:
            x=tuple(y[perm[i]] for i in range(n));truths=[None]*n
            for i,st in enumerate(sts):truths[perm[i]]=value(st,x)
            table.append(tuple(truths))
        reps.append(tuple(table))
    return min(reps)
def statement_pool(n):
    pool=[(k,i,-1) for i in range(n) for k in ('knight','knave')]
    pool += [(k,a,b) for a,b in itertools.combinations(range(n),2) for k in ('both_knights','both_knaves','same','different')]
    pool += [(k,-1,-1) for k in ('all_knights','at_least_one_knight','exactly_one_knight')]
    return pool
def render(st):
    kind,a,b=st
    if kind=='knight':return f'{NAMES[a]} is a knight.'
    if kind=='knave':return f'{NAMES[a]} is a knave.'
    if kind=='both_knights':return f'{NAMES[a]} and {NAMES[b]} are both knights.'
    if kind=='both_knaves':return f'{NAMES[a]} and {NAMES[b]} are both knaves.'
    if kind=='same':return f'{NAMES[a]} and {NAMES[b]} are the same type.'
    if kind=='different':return f'{NAMES[a]} and {NAMES[b]} are different types.'
    if kind=='all_knights':return 'All of us are knights.'
    if kind=='at_least_one_knight':return 'At least one of us is a knight.'
    if kind=='exactly_one_knight':return 'Exactly one of us is a knight.'
    raise ValueError(kind)
def make_puzzle(sts,x,pid):
    lines=['A knight always tells the truth. A knave always lies.','']
    lines += [f'{NAMES[i]} says: "{render(s)}"' for i,s in enumerate(sts)]
    lines += ['', 'Identify each person as a knight or a knave.']
    return {'id':pid,'puzzle':'\n'.join(lines),'statements':[list(s) for s in sts],'solution':roles(x)}
def verify(p):
    solutions=solve(p['statements'])
    if len(solutions)!=1 or roles(solutions[0])!=p['solution']:raise ValueError('Invalid solution '+p['id'])
def generate_fresh(n,quotas,existing,seed):
    seen={canonical(p['statements']) for p in existing}; pool=statement_pool(n);rng=random.Random(seed); selected=[]; counts=Counter();attempts=0
    while any(counts[x]<quota for x,quota in quotas.items()) and attempts<150000:
        attempts+=1;sts=tuple(rng.choice(pool) for _ in range(n));valid=solve(sts)
        if len(valid)!=1 or counts[valid[0]]>=quotas[valid[0]]:continue
        key=canonical(sts)
        if key in seen:continue
        seen.add(key);counts[valid[0]]+=1
        selected.append(make_puzzle(sts,valid[0],f'fresh{n}-{len(selected)+1:03d}'))
    if any(counts[x]<quota for x,quota in quotas.items()):raise RuntimeError(f'Could not generate balanced {n}-person test after {attempts} attempts: {counts}')
    rng.shuffle(selected)
    return selected,attempts

def question(p,condition='direct'):
    lines='\n'.join(f'{name}=knight or {name}=knave' for name in p['solution'])
    if condition=='scratchpad':
        return (p['puzzle']+'\n\nCheck each possible role assignment in the listed person order. K means knight; N means knave.'
                +' For each, write valid or fail followed by the first conflicting speaker. Then write FINAL ANSWER:'
                +' and one assignment per line.\n'+lines)
    return p['puzzle']+'\n\nGive only the final assignments, one per line.\nChoose one role for each person:\n'+lines
def old_question(p):
    # Must be identical to the 80-puzzle SFT training and validation prompt.
    lines='\n'.join(f'{name}=knight or {name}=knave' for name in p['solution'])
    return p['puzzle']+'\n\nGive only the final assignments, one per line.\nChoose one role for each person:\n'+lines
def answer(p):return '\n'.join(f'{n}={role}' for n,role in p['solution'].items())
def trace(p):
    lines=[]
    for x in itertools.product([False,True],repeat=len(p['solution'])):
        code=''.join('K' if v else 'N' for v in x);bad=contradictions(p['statements'],x)
        lines.append(f'{code}: fail {NAMES[bad[0]]}' if bad else f'{code}: valid')
    return '\n'.join(lines)
def parse(text,names,condition):
    text=text.replace('<think>','').replace('</think>','').strip()
    if condition=='scratchpad':
        parts=re.split(r'(?im)^\s*FINAL ANSWER\s*:\s*$',text)
        if len(parts)<2:return None
        text=parts[-1]
    found={}
    for line in text.splitlines():
        line=line.strip()
        if not line or re.fullmatch(r'FINAL ANSWER\s*:?',line,flags=re.I):continue
        m=re.fullmatch(r'(Alice|Bob|Carol|David)\s*=\s*(knight|knave)',line,flags=re.I)
        if not m:return None
        name=next((n for n in names if n.lower()==m.group(1).lower()),None)
        if name is None:return None
        role=m.group(2).lower()
        if name in found and found[name]!=role:return None
        found[name]=role
    return found if set(found)==set(names) else None

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-root',type=Path,default=Path.home()/'gpt2-reasoning-pilot')
    ap.add_argument('--qwen-root',type=Path,default=Path.home()/'qwen-reasoning-experiment')
    ap.add_argument('--dry-run',action='store_true',help='Generate and verify test data only; do not import torch or run models')
    ap.add_argument('--no-power',action='store_true',help='Disable Shelly logging')
    args=ap.parse_args(); root=args.data_root;qroot=args.qwen_root
    sft=qroot/'lora_80_pilot_20261223-225041-712968'; selfdir=qroot/'self_training_control_20261223-230837-162730'; dpo=qroot/'dpo_pilot_20261223-231927-397471'
    datadir=root/'combined_three_person_v1';pairfile=root/'gpt2_combined_followup_v1/puzzle_pairs.jsonl'
    originals={s:readl(datadir/(s+'.jsonl')) for s in ('train','validation','test')}
    oldpairs=readl(pairfile);existing3=[p for rows in originals.values() for p in rows]+[p for pair in oldpairs for p in (pair['first'],pair['second'])]
    for p in existing3:verify(p)
    fresh3,a3=generate_fresh(3,{x:3 for x in itertools.product([False,True],repeat=3)},existing3,SEED)
    # Four-person inputs are a separate, harder transfer test, not a matched in-distribution test.
    fresh4,a4=generate_fresh(4,{x:1 for x in itertools.product([False,True],repeat=4)},[],SEED+1)
    for p in fresh3+fresh4:verify(p)
    print(f'Generated fresh test: {len(fresh3)} three-person (attempts={a3}), {len(fresh4)} four-person (attempts={a4})',flush=True)
    print('All examples have one checked solution; 3-person truth tables exclude prior data and pairs under renaming.',flush=True)
    if args.dry_run:
        print('Dry run succeeded. No files were changed or model loaded.');return
    import torch
    import torch.nn.functional as F
    import transformers,peft
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from peft import PeftModel,LoraConfig,TaskType,get_peft_model
    import platform
    checkpoints={'sft':sft/'adapter','self_training':selfdir/'self_training/adapter','matched_control':selfdir/'matched_supplied/adapter','dpo':dpo/'adapter'}
    missing=[str(p) for p in checkpoints.values() if not (p/'adapter_config.json').exists()]
    if missing:raise FileNotFoundError('Required adapter configuration(s) missing: '+', '.join(missing))
    with (sft/'summary.json').open() as f:sft_summary=json.load(f)
    byid={p['id']:p for p in originals['train']};train=[byid[x] for x in sft_summary['train_puzzle_ids']]
    if len(train)!=80 or len({p['id'] for p in train})!=80:raise ValueError('Expected 80 distinct SFT training puzzles')
    run=qroot/('qwen_complete_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'));run.mkdir(parents=True,exist_ok=False)
    jsonlines(run/'fresh_three_person.jsonl',fresh3);jsonlines(run/'fresh_four_person.jsonl',fresh4)
    random.seed(SEED);torch.manual_seed(SEED);device=torch.device('mps' if torch.backends.mps.is_available() else 'cpu');dtype=torch.float16 if device.type=='mps' else torch.float32
    print('Run:',run,'Device:',device,'; 80 training puzzles, 40 fresh tests',flush=True)
    # Meter samples cover the session; phase timestamps allow inspection. Never infer
    # reliable energy automatically from an unchanging counter or battery endpoints.
    stop=threading.Event();power_path=run/'shelly.csv'
    def logger():
        op=build_opener(ProxyHandler({}))
        with power_path.open('x',newline='') as f:
            w=csv.DictWriter(f,fieldnames=['timestamp','power_w','energy_wh','output_on','error']);w.writeheader()
            while not stop.is_set():
                r={'timestamp':stamp(),'power_w':'','energy_wh':'','output_on':'','error':''}
                try:
                    with op.open('http://192.168.1.146/rpc/Switch.GetStatus?id=0',timeout=3) as resp:d=json.load(resp)
                    r.update(power_w=d['apower'],energy_wh=d['aenergy']['total'],output_on=d['output'])
                except Exception as e:r['error']=str(e)
                w.writerow(r);f.flush();stop.wait(2)
    thread=None
    if not args.no_power:thread=threading.Thread(target=logger,daemon=True);thread.start()
    summary={'settings':{'model':MODEL,'seed':SEED,'device':str(device),'dtype':str(dtype),'torch':torch.__version__,'transformers':transformers.__version__,'peft':peft.__version__,'battery_before':battery(),'fresh_three_count':len(fresh3),'fresh_four_count':len(fresh4),'energy_wh':None,'energy_note':'Not calculated; inspect logger for freezes, sampling coverage, resets and AC changes.'},'phases':{},'runs':{}}
    def begin(label):summary['phases'][label]={'start':stamp()};print('\n--- '+label+' ---',flush=True)
    def end(label):
        if device.type=='mps':torch.mps.synchronize()
        summary['phases'][label]['end']=stamp()
    def base():return AutoModelForCausalLM.from_pretrained(MODEL,dtype=dtype,attn_implementation='eager').to(device)
    tok=AutoTokenizer.from_pretrained(MODEL)
    end_id=tok.convert_tokens_to_ids('<|im_end|>')
    if end_id is None or end_id==tok.unk_token_id:raise ValueError('Qwen end-message token unavailable')
    def inputs(p,condition='direct'):
        return tok.apply_chat_template([{'role':'user','content':question(p,condition)}],tokenize=True,add_generation_prompt=True,enable_thinking=False,return_dict=True,return_tensors='pt').to(device)
    def token_logps(m,ids,prefix):
        logits=m(input_ids=ids,attention_mask=torch.ones_like(ids)).logits[:,prefix-1:-1,:].float()
        target=ids[:,prefix:]
        return F.log_softmax(logits,dim=-1).gather(-1,target.unsqueeze(-1)).squeeze(-1)[0]
    def clean(text):return text.replace('<think>','').replace('</think>','')
    def release(m,b=None):
        del m
        if b is not None:del b
        if device.type=='mps':torch.mps.empty_cache()
    try:
        # 1. Checker-generated scratchpad SFT from original base, with settings
        # matched to the original 80-puzzle answer-only SFT where practical.
        begin('scratchpad_training');random.seed(42);torch.manual_seed(42)
        m=get_peft_model(base(),LoraConfig(task_type=TaskType.CAUSAL_LM,r=8,lora_alpha=16,lora_dropout=0.05,target_modules=['q_proj','v_proj'],bias='none'))
        m.config.use_cache=False;m.train();opt=torch.optim.AdamW([p for p in m.parameters() if p.requires_grad],lr=1e-4);losses=[]
        for epoch in range(3):
            order=list(train);random.Random(42+epoch).shuffle(order);total=0.
            for idx,p in enumerate(order,1):
                prefix=inputs(p,'scratchpad')['input_ids'][0].tolist();target=tok.encode(trace(p)+'\n\nFINAL ANSWER:\n'+answer(p),add_special_tokens=False)+[end_id]
                if len(prefix)+len(target)>m.config.max_position_embeddings:raise ValueError('context exceeded '+p['id'])
                ids=torch.tensor([prefix+target],dtype=torch.long,device=device);labels=torch.tensor([[-100]*len(prefix)+target],dtype=torch.long,device=device)
                opt.zero_grad(set_to_none=True);loss=m(input_ids=ids,attention_mask=torch.ones_like(ids),labels=labels).loss
                if not torch.isfinite(loss):raise RuntimeError('Non-finite scratchpad loss')
                loss.backward();norm=torch.nn.utils.clip_grad_norm_([v for v in m.parameters() if v.requires_grad],1.)
                if not torch.isfinite(norm):raise RuntimeError('Non-finite scratchpad gradient')
                opt.step();total+=loss.item()
                if idx%20==0:print(f'  scratchpad epoch {epoch+1}/3 {idx}/{len(order)}',flush=True)
            losses.append(total/len(order));print(f'  epoch mean loss={losses[-1]:.4f}',flush=True)
        scratch=run/'scratchpad_adapter';m.save_pretrained(scratch);tok.save_pretrained(scratch)
        summary['scratchpad_training']={'losses':losses,'updates':len(train)*3,'start_model':MODEL,'train_ids':[p['id'] for p in train]};end('scratchpad_training');del opt,m
        if device.type=='mps':torch.mps.empty_cache()
        # 2. Group-relative policy-gradient pilot: one on-policy update per
        # mixed reward group, no KL or additional clipping epochs.
        begin('group_relative_training');random.seed(SEED);torch.manual_seed(SEED)
        m=PeftModel.from_pretrained(base(),str(checkpoints['sft']),is_trainable=True).to(device);m.eval();m.config.use_cache=True
        opt=torch.optim.AdamW([p for p in m.parameters() if p.requires_grad],lr=1e-6)
        group_puzzles=random.Random(SEED).sample(train,20);groups=[];updates=0
        with (run/'group_samples.jsonl').open('x') as gf:
            for idx,p in enumerate(group_puzzles,1):
                batch=inputs(p);prefix=batch['input_ids'].shape[1];samples=[];rewards=[];entries=[]
                group_start=stamp()
                for j in range(4):
                    with torch.inference_mode():out=m.generate(**batch,max_new_tokens=96,do_sample=True,temperature=1.0,top_p=1.0,top_k=0,repetition_penalty=1.0,pad_token_id=tok.eos_token_id)
                    ids=out.clone().detach();response=tok.decode(ids[0,prefix:],skip_special_tokens=True);parsed=parse(clean(response),list(p['solution']),'direct');reward=float(parsed==p['solution'])
                    samples.append(ids);rewards.append(reward);entries.append({'sample':j+1,'response':response,'parsed':parsed,'reward':reward,'generated_tokens':int(ids.shape[1]-prefix)})
                rt=torch.tensor(rewards,dtype=torch.float32,device=device);std=rt.std(unbiased=False);updated=False
                if std.item()>0:
                    advantages=(rt-rt.mean())/(std+1e-6);opt.zero_grad(set_to_none=True)
                    for ids,adv in zip(samples,advantages):
                        # The model remains in eval mode, but gradients are enabled.
                        lp=token_logps(m,ids,prefix)
                        loss=-(lp.mean()*adv)/len(samples)
                        if not torch.isfinite(loss):raise RuntimeError('Non-finite reward loss')
                        loss.backward()
                    norm=torch.nn.utils.clip_grad_norm_([v for v in m.parameters() if v.requires_grad],1.)
                    if not torch.isfinite(norm):raise RuntimeError('Non-finite reward gradient')
                    opt.step();updates+=1;updated=True
                row={'id':p['id'],'start':group_start,'end':stamp(),'expected':p['solution'],'rewards':rewards,'updated':updated,'samples':entries};groups.append(row);gf.write(json.dumps(row)+'\n');gf.flush()
                print(f'  group {idx}/20 {p["id"]}: correct={int(sum(rewards))}/4; '+('update' if updated else 'skip'),flush=True)
        group_adapter=run/'group_relative_adapter';m.save_pretrained(group_adapter);tok.save_pretrained(group_adapter)
        summary['group_relative_training']={'puzzle_ids':[p['id'] for p in group_puzzles],'updates':updates,'groups':len(groups),'group_size':4,'learning_rate':1e-6,'reward':'1 exact correct; 0 incorrect or invalid','sampling':'temperature=1, top_p=1, top_k=0','algorithm':'one on-policy group-normalized policy-gradient update per mixed group, no KL'};end('group_relative_training');del opt,m
        if device.type=='mps':torch.mps.empty_cache()
        # 3. Pre-specified single fresh comparison of original and all pilot checkpoints.
        checkpoints.update(group_relative=group_adapter,scratchpad=scratch)
        conditions=[('base',None,'direct')]+[(k,checkpoints[k],'scratchpad' if k=='scratchpad' else 'direct') for k in ('sft','self_training','matched_control','dpo','group_relative','scratchpad')]
        original_counts=Counter(tuple(p['solution'][n] for n in NAMES[:3]) for p in train);majority=original_counts.most_common(1)[0][0]
        global_role=Counter(v for p in train for v in p['solution'].values()).most_common(1)[0][0]
        fixed3=dict(zip(NAMES[:3],majority));fixed4={**fixed3,'David':global_role}
        summary['fixed_baselines']={'three_person_answer':fixed3,'four_person_answer':fixed4,'three_person_correct':sum(p['solution']==fixed3 for p in fresh3),'four_person_correct':sum(p['solution']==fixed4 for p in fresh4)}
        for label,adapter,condition in conditions:
            begin('evaluate_'+label);m=base()
            if adapter is not None:m=PeftModel.from_pretrained(m,str(adapter)).to(device)
            m.eval();m.config.use_cache=True;records=[]
            with (run/(label+'_fresh_results.jsonl')).open('x') as f:
                for i,p in enumerate(fresh3+fresh4,1):
                    batch=inputs(p,condition)
                    if device.type=='mps':torch.mps.synchronize()
                    started=stamp();t0=time.monotonic()
                    with torch.inference_mode():out=m.generate(**batch,max_new_tokens=768 if condition=='scratchpad' else 256,do_sample=False,pad_token_id=tok.eos_token_id)
                    if device.type=='mps':torch.mps.synchronize()
                    seconds=time.monotonic()-t0;generated=out[0][batch['input_ids'].shape[1]:];raw=tok.decode(generated,skip_special_tokens=False);response=tok.decode(generated,skip_special_tokens=True);parsed=parse(clean(response),list(p['solution']),condition)
                    r={'id':p['id'],'size':len(p['solution']),'question':question(p,condition),'raw_response':raw,'parsed':parsed,'expected':p['solution'],'correct':parsed==p['solution'],'generated_tokens':len(generated),'hit_token_limit':len(generated)>=(768 if condition=='scratchpad' else 256),'start':started,'end':stamp(),'elapsed_seconds':seconds}
                    records.append(r);f.write(json.dumps(r)+'\n');f.flush()
                    if i%10==0:print(f'  {label}: {i}/{len(fresh3)+len(fresh4)}',flush=True)
            metrics={}
            for n in (3,4):
                rows=[r for r in records if r['size']==n];patterns=Counter(tuple(r['parsed'][k] for k in r['expected']) for r in rows if r['parsed'] is not None)
                metrics[str(n)]={'correct':sum(r['correct'] for r in rows),'total':len(rows),'parseable':sum(r['parsed'] is not None for r in rows),'hit_token_limit':sum(r['hit_token_limit'] for r in rows),'distinct_answers':len(patterns),'total_seconds':sum(r['elapsed_seconds'] for r in rows),'total_tokens':sum(r['generated_tokens'] for r in rows)}
            summary['runs'][label]=metrics;end('evaluate_'+label)
            print(f'  {label}: 3-person {metrics["3"]["correct"]}/{len(fresh3)}, 4-person {metrics["4"]["correct"]}/{len(fresh4)}',flush=True)
            del m
            if device.type=='mps':torch.mps.empty_cache()
        summary['settings']['battery_after']=battery();summary['settings']['completed_at']=stamp();jsonfile(run/'summary.json',summary)
        print('\n========== FRESH COMPARISON ==========')
        print(f'Fixed training-only baseline: 3-person {summary["fixed_baselines"]["three_person_correct"]}/{len(fresh3)}; 4-person {summary["fixed_baselines"]["four_person_correct"]}/{len(fresh4)}')
        for label,metrics in summary['runs'].items():
            a,b=metrics['3'],metrics['4'];print(f'{label:16s} 3-person {a["correct"]}/{a["total"]} (parse {a["parseable"]}, cap {a["hit_token_limit"]}); 4-person {b["correct"]}/{b["total"]} (parse {b["parseable"]}, cap {b["hit_token_limit"]})')
        print('Group-relative updates:',updates,'/20; Energy: check shelly.csv, not automatically measured')
        print('Saved:',run)
    finally:
        stop.set()
        if thread is not None:thread.join(timeout=5)
        print('Power log:',power_path if not args.no_power else 'disabled',flush=True)

if __name__=='__main__':main()
