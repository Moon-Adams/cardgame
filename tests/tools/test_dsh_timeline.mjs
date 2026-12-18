import {test} from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFileSync} from 'node:child_process'
import {ticket,home,read,put,start,deliver} from '../../tools/dsh_timeline/plugin.mjs'

const project=fileURLToPath(new URL('../../',import.meta.url))
function setup(t) {
  const root=fs.mkdtempSync(path.join(project,'reports/codex/timeline-'))
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}))
  const targets={repair:{session:'session-test',task:'task-test'}}
  const calls=[]
  const ctx={
    schedule:{view:async ({id})=>({id,target:{kind:'session',sessionId:'session-test'}})},
    sessionController:{prompt:async req=>{calls.push(req);return {accepted:true}}}
  }
  const folder=path.join(root,'tools/dsh_timeline')
  fs.mkdirSync(folder,{recursive:true})
  for(const file of ['plugin.mjs','cli.mjs'])fs.copyFileSync(path.join(project,'tools/dsh_timeline',file),path.join(folder,file))
  return {ctx,root,calls,binding:{root,targets}}
}
test('MCP → 文件通知 → 指定原会话，拒绝改目标，重放不重复',async t=>{
  const {ctx,root,calls,binding}=setup(t)
  const close=start(ctx,binding)
  t.after(close)
  const messages=[{method:'initialize',params:{protocolVersion:'2025-06-18'}},
    {method:'tools/list'},{method:'tools/call',params:{name:'timeline_probe',arguments:{lane:'repair',session:'other'}}},
    {method:'tools/call',params:{name:'timeline_probe',arguments:{lane:'repair'}}}]
  const input=messages.map((x,id)=>JSON.stringify({id,jsonrpc:'2.0',...x})).join('\n')+'\n'
  const out=execFileSync(process.execPath,['tools/dsh_timeline/cli.mjs','mcp'],{input,encoding:'utf8',cwd:root})
  const replies=out.trim().split('\n').map(line=>JSON.parse(line))
  assert.equal(replies[2].error.code,-32602)
  const ack=JSON.parse(replies[3].result.content[0].text)
  assert.equal(ack.accepted,null)
  const file=path.join(home(root),'receipts',ack.requestId+'.json')
  for(let i=0;i<60&&!fs.existsSync(file);i++)await new Promise(r=>setTimeout(r,50))
  assert.equal(read(file).accepted,true)
  assert.equal(calls[0].mode,'queue')
  assert.equal(calls[0].sessionId,'session-test')
  assert.match(calls[0].content[0].text,/不要调用工具/)
  await deliver(ctx,binding,ack)
  assert.equal(calls.length,1)
})
test('会话变更时拒投，输入不能替换正文',async t=>{
  const {ctx,root,calls,binding}=setup(t)
  const msg={...ticket(root,'repair','probe'),text:'UNTRUSTED'}
  binding.targets.repair.session='session-other'
  await assert.rejects(deliver(ctx,binding,msg),/binding changed/)
  binding.targets.repair.session='session-test'
  await deliver(ctx,binding,msg)
  assert.ok(!calls[0].content[0].text.includes(msg.text))
})
test('验收、检查点和派工一致才可通知，过期请求不补投',async t=>{
  const {ctx,root,calls,binding}=setup(t)
  const commit=round=>{
    const data={review_round:round,current_plan_id:'C'+round}
    for(const file of ['latest-review','handoff-check'])put(path.join(root,'reports/codex',file+'.json'),data)
  }
  commit(1)
  const page=path.join(root,'cooperation_doc/llm-handoff/REPAIR_TASK.md')
  fs.mkdirSync(path.dirname(page),{recursive:true})
  fs.writeFileSync(page,'# 仅返修会话 · C0\n')
  assert.throws(()=>ticket(root,'repair','notify','C1'),/Dispatch/)
  fs.writeFileSync(page,'# 仅返修会话 · C1\n')
  const message=ticket(root,'repair','notify','C1')
  commit(2)
  await assert.rejects(deliver(ctx,binding,message),/Review not aligned/)
  assert.equal(calls.length,0)
})


import {publish,receive} from '../../tools/dsh_timeline/reverse.mjs'
import {createHash} from 'node:crypto'
test('反向投递只认正式交件，重复提交与收件不二次发送，验收独立',t=>{
  const {root}=setup(t)
  const e={lane:'forward',id:'M1',at:'2026-12-13T20:01:00Z',evidence:'proof.md',sha:{'proof.md':createHash('sha256').update('x').digest('hex')}}
  const binding={thread:'00000000-0000-0000-0000-000000000000',root}
  const messages=[]
  const send=(_cfg,msg)=>{messages.push(msg);return 'mock'}
  const file=path.join(root,'reports/deepseek/watch/ds-work.json')
  put(path.join(home(root),'codex-binding.json'),binding)
  fs.writeFileSync(path.join(root,e.evidence),'x')
  put(file,{sent:{}})
  assert.throws(()=>publish(root,e,send),/formal/)
  put(file,{sent:{'forward/M1':e}})
  assert.equal(publish(root,e,send).state,'queued')
  assert.equal(publish(root,e,send).state,'queued')
  assert.deepEqual(receive(root,e).changed,[])
  assert.equal(publish(root,e,send).state,'received')
  fs.writeFileSync(path.join(root,e.evidence),'changed')
  assert.deepEqual(receive(root,e).changed,['proof.md'])
  assert.equal(messages.length,1)
  assert.match(messages[0],/reverse.mjs check/)
})
test('版本报障有独立编号，投递异常保留交件，不循环重发',t=>{
  const {root}=setup(t)
  const e={lane:'repair',id:'M2',issue_id:'v1',at:'2026-12-13T20:01:00Z',evidence:'proof.md',sha:{'proof.md':'example'}}
  const file=path.join(root,'reports/deepseek/watch/ds-work.json')
  put(path.join(home(root),'codex-binding.json'),{thread:'00000000-0000-0000-0000-000000000000',root})
  put(file,{issues:{'repair/M2/v1':e}})
  let n=0
  const failure=()=>{n++;throw Error('ENOENT')}
  assert.equal(publish(root,e,failure).state,'unconfirmed')
  assert.equal(publish(root,e,failure).state,'unconfirmed')
  assert.equal(n,1)
  assert.deepEqual(read(file).issues['repair/M2/v1'],e)
  put(path.join(root,'reports/codex/wake/enabled.json'),{})
  assert.equal(publish(root,e,failure).state,'background-owner')
})

test('新版插件启动时补送旧宿主期间的答复，只投原领取人一次',async t=>{
  const {ctx,root,calls,binding}=setup(t)
  const key='a'.repeat(64)
  const file=path.join(root,'cooperation_doc/llm-handoff/REPAIR_TASK.md')
  fs.mkdirSync(path.dirname(file),{recursive:true})
  fs.writeFileSync(file,'\x60\x60\x60ds-tasks\n[{"id":"Q1","files":["a.py"]}]\n\x60\x60\x60\n')
  put(path.join(root,'reports/deepseek/watch/ds-work.json'),{work:{repair:{id:'Q1',since:'s',files:['a.py']}},
    decisions:{[key]:{lane:'repair',key,id:'Q1',claim:'s',answer:'私有答案，不应进入提示词'}}})
  const close=start(ctx,binding)
  try{
    const ask=ticket(root,'repair','answer',key)
    const receipt=path.join(home(root),'receipts',ask.requestId+'.json')
    for(let i=0;i<40&&!fs.existsSync(receipt);i++)await new Promise(r=>setTimeout(r,35))
    assert.equal(read(receipt).accepted,true)
    assert.equal(read(path.join(home(root),'host.json')).answers,true)
    await deliver(ctx,binding,ask)
    assert.equal(calls.length,1)
    assert.match(calls[0].content[0].text,/resume repair/)
    assert.doesNotMatch(calls[0].content[0].text,/私有答案/)
  }finally{close()}
})
test('收件中断后复查同一版本，未确认投递可补收，已收件待复验不丢失',t=>{
  const {root}=setup(t)
  const e={lane:'repair',id:'QA-a',at:'2026-12-13T20:01:00Z',evidence:'proof.md',sha:{'proof.md':'old'}}
  put(path.join(root,'reports/deepseek/watch/ds-work.json'),{sent:{'repair/QA-a':e}})
  assert.equal(receive(root,e).intake,'recovered')
  assert.equal(receive(root,e).intake,'awaiting-review')
  assert.deepEqual(receive(root,e).changed,['proof.md'])
})

test('催单仅向同一空闲工单入队一次，提交或领取后旧提醒作废',async t=>{
  const {root,binding,ctx,calls}=setup(t)
  const {createHash}=await import('node:crypto')
  const page='cooperation_doc/llm-handoff/REPAIR_TASK.md'
  const source='reports/deepseek/watch/ds-work.json'
  const file=f=>path.join(root,f)
  const work={work:{},sent:{}}
  put(file(source),work)
  put(file(page),{dispatch:'M005'})
  put(file('reports/codex/latest-review.json'),{current_plan_id:'C493'})
  put(path.join(home(root),'host.json'),{state:'ready',nudge:true})
  put(path.join(home(root),'published.json'),{published:'C493',
    files:{[page]:createHash('sha256').update(fs.readFileSync(file(page))).digest('hex')},
    lanes:{repair:{id:'QA-M005',status:'queued',requestId:'original'}}})
  const ack=path.join(home(root),'receipts/original.json')
  const first=()=>ticket(root,'repair','nudge','nudge/QA-M005/ready')
  put(ack,{accepted:true,at:new Date().toISOString()})
  assert.throws(first,/Too early/)
  const since='2020-01-01T12:00:00Z'
  put(ack,{accepted:true,at:since})
  const reminder=first()
  await deliver(ctx,binding,reminder)
  await deliver(ctx,binding,reminder)
  assert.equal(calls.length,1)
  assert.match(calls[0].content[0].text,/resume repair/)
  work.work.repair={id:'QA-M005',since}
  put(file(source),work)
  assert.throws(first,/Stale/)
  const retry=ticket(root,'repair','nudge','nudge/QA-M005/'+since)
  assert.notEqual(retry.requestId,reminder.requestId)
  work.sent['repair/QA-M005']={}
  put(file(source),work)
  await assert.rejects(deliver(ctx,binding,retry),/Stale/)
  assert.equal(calls.length,1)
})
