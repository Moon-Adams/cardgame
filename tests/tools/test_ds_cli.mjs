import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { copyFile, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const exec = promisify(execFile)
const tools = fileURLToPath(new URL('../../tools/', import.meta.url))
const handoff = 'cooperation_doc/llm-handoff'
const schedule = handoff + '/full_schedule/M01-test.md'
const sharedFile = 'python/native_author/a.py'
const forward = { id: 'M020-v1', requires: ['M001'], files: [sharedFile], tests: ['test_named'] }
const repair = { id: 'QA-X-v1', requires: [], files: [sharedFile], tests: ['test_named'] }
const receipts = { forward: 'SUBMISSION.md', repair: 'DS_TO_CODEX.md' }

function dispatch(task) {
  return '# 派工\n\n```ds-tasks\n' + JSON.stringify([task], null, 2) + '\n```\n'
}

async function fixture(t, accepted = true) {
  const root = await mkdtemp(join(tools, '..', 'reports', 'codex', 'cardgame-ds-cli-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const write = (path, content) => writeFile(join(root, path), content, 'utf8')
  const read = (path) => readFile(join(root, path), 'utf8')
  const setAcceptance = (value) => write(
    schedule, '## M001 前置任务\n\n- [' + (value ? 'x' : ' ') + '] C 验收\n',
  )
  for (const dir of ['tools', handoff + '/full_schedule', 'python/native_author', 'reports/deepseek/example']) {
    await mkdir(join(root, dir), { recursive: true })
  }
  for (const script of ['ds.mjs', 'check_ds_task.mjs', 'ds_text.mjs', 'ds_mcp.mjs', 'bc_dispatch.mjs']) {
    await copyFile(join(tools, script), join(root, 'tools', script))
  }
  await write(handoff + '/FORWARD_TASK.md', dispatch(forward))
  await write(handoff + '/REPAIR_TASK.md', dispatch(repair))
  await write(handoff + '/SUBMISSION.md', '# 前向回执\n')
  await write(handoff + '/DS_TO_CODEX.md', '# 返修回执\n')
  await write(sharedFile, '# 隔离用源文件\n')
  await setAcceptance(accepted)
  const evidence = 'reports/deepseek/example/evidence.md'
  await write(evidence, '# 交付证据\n\n具名自测 test_named 通过。\n')

  async function run(...args) {
    try {
      const { stdout, stderr } = await exec(process.execPath, ['tools/ds.mjs', ...args], {
        cwd: root, timeout: 10_000, env:{...process.env,DSH_HOME:join(root,'ds-host')},
      })
      return { code: 0, stdout, stderr }
    } catch (error) {
      if (typeof error.code !== 'number') throw error
      return { code: error.code, stdout: error.stdout, stderr: error.stderr }
    }
  }

  return { root, run, read, write, evidence, setAcceptance }
}

function details(result) {
  return result.stdout + result.stderr
}

function success(result) {
  assert.equal(result.code, 0, details(result))
  return JSON.parse(result.stdout)
}

function rejected(result) {
  assert.notEqual(result.code, 0, details(result))
}

test('前置未获 C 签收时无法领取，签收后可领取', async (t) => {
  const { run, setAcceptance } = await fixture(t, false)
  assert.equal(success(await run('next', 'forward')).task, null)
  rejected(await run('claim', 'forward', forward.id))

  await setAcceptance(true)
  assert.equal(success(await run('next', 'forward')).task, forward.id)
  success(await run('claim', 'forward', forward.id))
})

test('前向和返修并发争抢同一文件时只有一线领到', async (t) => {
  const { run } = await fixture(t)
  const results = await Promise.all([
    run('claim', 'forward', forward.id),
    run('claim', 'repair', repair.id),
  ])

  assert.equal(results.filter((result) => result.code === 0).length, 1, results.map(details).join('\n'))
  const [winningLane, winningTask, losingLane] = results[0].code === 0
    ? ['forward', forward, 'repair']
    : ['repair', repair, 'forward']
  assert.equal(success(await run('next', winningLane)).task, winningTask.id)
  assert.equal(success(await run('next', losingLane)).task, null)
})

test('一线释放整个工单后，另一线可领取共享文件', async (t) => {
  const { run } = await fixture(t)
  success(await run('claim', 'forward', forward.id))
  rejected(await run('claim', 'repair', repair.id))
  success(await run('release', 'forward', forward.id))

  assert.equal(success(await run('next', 'repair')).task, repair.id)
  success(await run('claim', 'repair', repair.id))
})

test('不能领取仅在另一线派工的工单', async (t) => {
  const { run } = await fixture(t)
  rejected(await run('claim', 'forward', repair.id))
  rejected(await run('claim', 'repair', forward.id))

  assert.equal(success(await run('next', 'forward')).task, forward.id)
  assert.equal(success(await run('next', 'repair')).task, repair.id)
})

for (const [lane, task, otherLane] of [
  ['forward', forward, 'repair'],
  ['repair', repair, 'forward'],
]) {
  test(lane + ' 提交后跳过同版工单并仅更新本线回执', async (t) => {
    const { run, read, evidence } = await fixture(t)
    const ownReceipt = handoff + '/' + receipts[lane]
    const otherReceipt = handoff + '/' + receipts[otherLane]
    const otherBefore = await read(otherReceipt)

    success(await run('claim', lane, task.id))
    const ownBeforeSubmit = await read(ownReceipt)
    success(await run('submit', lane, task.id, evidence))

    const submitted = await read(ownReceipt)
    assert.notEqual(submitted, ownBeforeSubmit)
    assert.ok(submitted.includes(task.id), submitted)
    assert.ok(submitted.includes(evidence), submitted)
    assert.equal(await read(otherReceipt), otherBefore)
    assert.equal(success(await run('next', lane)).task, null)
    rejected(await run('claim', lane, task.id))
    assert.equal(await read(ownReceipt), submitted)
    assert.equal(await read(otherReceipt), otherBefore)
  })
}

test('resume 恢复在手项，test 返回本单建议，review 发现提交后源变动', async t => {
  const {run,write,evidence,read}=await fixture(t)
  success(await run('claim','forward',forward.id))
  assert.deepEqual(success(await run('resume','forward')).active.files,[sharedFile])
  assert.deepEqual(success(await run('test','forward',forward.id)).tests,forward.tests)
  success(await run('submit','forward',forward.id,evidence))
  const receipt=await read(handoff+'/SUBMISSION.md')
  success(await run('submit','forward',forward.id,evidence))
  assert.equal(await read(handoff+'/SUBMISSION.md'),receipt)
  await write(sharedFile,'changed')
  const review = success(await run('review','forward'))
  const delivery = review.deliveries[0]
  assert.deepEqual(delivery.changed,[sharedFile])
  assert.deepEqual(success(await run('review','forward',delivery.id)),review)
  const {changed, ...indexEntry} = delivery
  assert.deepEqual(success(await run('review-index','forward')), {...review,deliveries:[indexEntry]})
})

test('两线可为已领工单报障，同版重试幂等，改摘要须换问题版本', async t => {
  const {run,read,write,evidence}=await fixture(t)
  const statePath='reports/deepseek/watch/ds-work.json'
  const issue='ISSUE-1-v1'
  const publish=(lane,job,version=issue)=>run('report_issue',lane,job.id,version,evidence)
  rejected(await publish('forward',forward))
  for (const [lane,job] of [['forward',forward],['repair',repair]]) {
    const receipt=handoff+'/'+receipts[lane]
    const before=await read(receipt)
    success(await run('claim',lane,job.id))
    const first=success(await publish(lane,job))
    const snapshot=await read(statePath)
    assert.equal(first.issue_id,issue)
    assert.deepEqual(Object.keys(first.sha),[sharedFile,evidence])
    assert.match(first.sha[sharedFile],/^[a-f0-9]{64}$/)
    assert.deepEqual(JSON.parse(snapshot).issues[`${lane}/${job.id}/${issue}`],first)
    assert.deepEqual(success(await publish(lane,job)),first)
    await write(sharedFile,`# ${lane} 证据对应的另一份源码\n`)
    rejected(await publish(lane,job))
    assert.equal(await read(statePath),snapshot)
    const next=success(await publish(lane,job,'ISSUE-1-v2'))
    assert.notEqual(next.sha[sharedFile],first.sha[sharedFile])
    assert.equal(await read(receipt),before)
    assert.equal(success(await run('resume',lane)).active.id,job.id)
    success(await run('release',lane,job.id))
    rejected(await publish(lane,job,'ISSUE-1-v3'))
  }
})

test('next 和 resume 只返回本线最新报障验收摘要', async t => {
  const {root,run,write}=await fixture(t)
  assert.equal(Object.hasOwn(success(await run('next','forward')),'eventReview'),false)
  await mkdir(join(root,'reports/codex/events'),{recursive:true})
  const summary={id:'ISSUE-1-v1',at:'2026-12-12T00:00:00.000Z',status:'verified',report:'reports/codex/events/review.md'}
  await write('reports/codex/events/forward-latest.json',JSON.stringify({...summary,details:'详细证据'}))
  for (const op of ['next','resume']) {
    assert.deepEqual(success(await run(op,'forward')).eventReview,summary)
    assert.equal(Object.hasOwn(success(await run(op,'repair')),'eventReview'),false)
  }
})

test('实读两线宿主：旧档、同次重试、手工触发与返修领单后的空查',async t=>{
  const {root,run,read,write}=await fixture(t)
  const folder=join(root,'ds-host','storages')
  await mkdir(folder,{recursive:true})
  const ids={forward:'schedule-5ba99e52-c99c-4ef2-9cae-97fb312eb4d7',repair:'schedule-c3eab46c-e660-445e-ad72-6731b3c87bb7'}
  const tasks={}
  const times=new Map()
  const start=Date.now()-3600000
  const at=n=>times.get(n) || new Date(start+n*60000).toISOString()
  async function host(lane,minutes,n) {
    const id=ids[lane]
    tasks[id]={status:'active',record:{id,rrule:'DTSTART:20200101T000000Z\nRRULE:FREQ=MINUTELY;INTERVAL='+minutes},
      lastDelivery:{scheduledAt:at(n),deliveredAt:at(n)}}
    await write('ds-host/storages/schedule.json',JSON.stringify({tables:{tasks}}))
  }
  const page=lane=>handoff+'/'+lane.toUpperCase()+'_TASK.md'
  const emptyPage='```ds-tasks\n[]\n```\n'
  for (const lane of ['forward','repair']) {
    const base=lane==='forward'?10:30
    await write(page(lane),emptyPage)
    await host(lane,base,1)
    const poll=async(...args)=>run('poll',lane,...args)
    assert.equal(success(await poll('empty',at(1))).empty,1)
    assert.equal(success(await poll('empty',at(1).replace('Z','+00:00'))).empty,1)
    rejected(await poll('empty',at(2)))
    await host(lane,base,2)
    const change=success(await poll('empty',at(2)))
    assert.equal(change.minutes,lane==='forward'?30:90)
    assert.equal(change.hostSynced,false)
    assert.ok(success(await poll('empty',at(2))).schedulerAction)
    await host(lane,base,3)
    rejected(await poll('empty',at(3),change.minutes.toString()))
    rejected(await poll('empty',at(3)))
    assert.equal(success(await poll('show')).empty,0)
    await host(lane,change.minutes,3)
    assert.equal(success(await poll('show')).hostSynced,true)
    const rule=tasks[ids[lane]].record.rrule
    tasks[ids[lane]].record.rrule=rule.replace('20200101','20990101')
    await write('ds-host/storages/schedule.json',JSON.stringify({tables:{tasks}}))
    rejected(await poll('empty',at(3)))
    await host(lane,change.minutes,3)
    assert.equal(success(await poll('empty',at(3))).empty,1)
    await write(page(lane),dispatch(lane==='forward'?forward:repair))
    const job=lane==='forward'?forward:repair
    // Actual delivery precedes the work of this turn.
    const record=tasks[ids[lane]].lastDelivery
    record.scheduledAt=record.deliveredAt=new Date(Date.now()-30000).toISOString()
    await write('ds-host/storages/schedule.json',JSON.stringify({tables:{tasks}}))
    const claimed=success(await run('claim',lane,job.id))
    assert.equal(claimed.poll.minutes,base)
    assert.equal(claimed.poll.empty,0)
    assert.equal(claimed.poll.hostSynced,false)
    const brief=await exec(process.execPath,['tools/check_ds_task.mjs',lane,'--brief'],
      {cwd:root,env:{...process.env,DSH_HOME:join(root,'ds-host')}})
    assert.deepEqual(JSON.parse(brief.stdout).poll,claimed.poll)
    const info=JSON.parse(brief.stdout)
    assert.equal(info.start.resume,'node tools/ds.mjs resume '+lane)
    assert.ok(info.start.instruction.includes('claim '+lane))
    const ack=await exec(process.execPath,['tools/check_ds_task.mjs',lane,'--ack',info.sha256],{cwd:root})
    assert.deepEqual(JSON.parse(ack.stdout).start,info.start)
    const statePath='reports/deepseek/watch/ds-work.json'
    // A pre-fix claim can have no lane clock when this version receives its release/submit.
    const legacy=JSON.parse(await read(statePath))
    delete legacy.poll[lane]
    await write(statePath,JSON.stringify(legacy))
    if (lane==='forward') {
      success(await run('release',lane,job.id))
      await write(page(lane),emptyPage)
    } else {
      success(await run('submit',lane,job.id,'reports/deepseek/example/evidence.md'))
    }
    tasks[ids[lane]].record.rrule='DTSTART:20200101T000000Z\nRRULE:FREQ=MINUTELY;INTERVAL='+base
    await write('ds-host/storages/schedule.json',JSON.stringify({tables:{tasks}}))
    rejected(await poll('empty',record.scheduledAt))
    times.set(4,new Date().toISOString())
    await host(lane,base,4)
    assert.equal(success(await poll('empty',at(4))).empty,1)
    success(await poll('new','review-1'))
    const newer=success(await poll('new','review-2'))
    assert.equal(newer.empty,0)
    assert.equal(success(await poll('new','review-1')).handoff,'review-2')
  }
  times.set(5,new Date(Date.now()+600000).toISOString())
  await host('repair',30,5)
  rejected(await run('poll','repair','empty',at(5)))
  await write('ds-host/storages/schedule.json','{}')
  rejected(await run('poll','repair','empty',at(4),'30'))
  assert.equal(success(await run('poll','repair','show')).host.minutes,null)
})

test('中文路径与多行文本，保留 BOM、CRLF，拒绝歧义、过期写和部分补丁', async t => {
  const {run,read,write}=await fixture(t)
  const file='python/native_author/物料 属性.py'
  await write(handoff+'/FORWARD_TASK.md',dispatch({...forward,files:[file]}))
  const edit=(op,data={})=>run(op,'forward',forward.id,file,JSON.stringify(data))
  rejected(await edit('write',{text:'未领取'}))
  success(await run('claim','forward',forward.id))
  const original='\uFEFF# 保护标记\r\n名称 = "棋子"\r\n# 行\r\n# 行\r\n'
  success(await edit('write',{text:original}))
  const first=success(await edit('read',{start:1,end:2}))
  assert.equal(first.text,'# 保护标记\n名称 = "棋子"')
  assert.equal(first.encoding,'UTF-8 BOM')
  rejected(await edit('write',{text:'无摘要覆盖'}))
  const pair={old_text:'# 保护标记\n名称',new_text:'# 🏳️ 保护\n标题'}
  rejected(await edit('patch',{edits:[pair,{old_text:'# 行',new_text:'歧义'}]}))
  assert.equal(await read(file),original)
  const saved=success(await edit('patch',{sha256:first.sha256,edits:[pair,
    {old_text:'棋子',new_text:'字面量 $& 和 $1'}]}))
  assert.equal(saved.verified,true)
  rejected(await edit('write',{text:'过期',sha256:first.sha256}))
  rejected(await edit('verify',{sha256:first.sha256}))
  assert.equal(success(await edit('verify',{sha256:saved.sha256})).newline,'CRLF')
  success(await edit('replace',{old_text:'标题',new_text:'名字'}))
  success(await edit('append',{text:'# 尾行\n'}))
  assert.equal(await read(file),'\uFEFF# 🏳️ 保护\r\n名字 = "字面量 $& 和 $1"\r\n# 行\r\n# 行\r\n# 尾行\r\n')
  await write(file,Buffer.from([0xff,0xfe,0x01]))
  rejected(await edit('append',{text:'不得覆盖损坏内容'}))
})

test('仅限持有文件、自己的回执和证据，撤单、交还及提交均收回写权', async t => {
  const {run,read,write}=await fixture(t)
  success(await run('claim','repair',repair.id))
  const append=file=>run('append','repair',repair.id,file,JSON.stringify({text:'追加\n'}))
  for(const file of [handoff+'/SUBMISSION.md',handoff+'/REPAIR_TASK.md',
    'reports/deepseek/watch/ds-work.json','../outside',schedule,'deepseek.local.json'])
    rejected(await append(file))
  success(await append(handoff+'/DS_TO_CODEX.md'))
  const proof='reports/deepseek/repair/'+repair.id+'/evidence.md'
  success(await run('write','repair',repair.id,proof,JSON.stringify({text:'实测中文'})))
  assert.equal(await read(proof),'实测中文')
  await write(handoff+'/REPAIR_TASK.md',dispatch({...repair,files:['b.py']}))
  rejected(await append(sharedFile))
  await write(handoff+'/REPAIR_TASK.md',dispatch(repair))
  success(await run('release','repair',repair.id))
  rejected(await append(sharedFile))
  success(await run('claim','repair',repair.id))
  success(await run('submit','repair',repair.id,proof))
  rejected(await append(proof))
})

test('MCP stdio 在独立的前向和返修进程中写入中文和报障，不能从请求切换身份', async t => {
  const {root,run,read,evidence}=await fixture(t)
  for(const [lane,job] of [['forward',forward],['repair',repair]]){
    success(await run('claim',lane,job.id))
    const args={id:job.id,path:sharedFile,text:'# '+lane+' 中文“属性”\n# 第二行 🎲\n'}
    const messages=[
      {id:1,method:'initialize',params:{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'test',version:'1'}}},
      {method:'notifications/initialized'},
      {id:2,method:'tools/list'},
      {id:3,method:'tools/call',params:{name:'ds_append',arguments:args}},
      {id:4,method:'tools/call',params:{name:'ds_read',arguments:{id:job.id,path:sharedFile}}},
      {id:5,method:'tools/call',params:{name:'ds_append',arguments:{...args,lane:'other'}}},
      {id:6,method:'tools/call',params:{name:'ds_append',arguments:{...args,path:handoff+'/PLAN.md'}}},
      {id:7,method:'tools/call',params:{name:'ds_report_issue',arguments:{id:job.id,issue_id:'ISSUE-MCP-v1',evidence}}},
    ]
    const result=exec(process.execPath,['tools/ds.mjs','mcp',lane],{cwd:root,timeout:10000})
    result.child.stdin.end(messages.map(m=>JSON.stringify({jsonrpc:'2.0',...m})+'\n').join(''))
    const {stdout}=await result
    const replies=stdout.trim().split('\n').map(line=>JSON.parse(line))
    assert.equal(replies.length,7)
    assert.equal(replies[0].result.protocolVersion,'2025-06-18')
    const reportTool=replies[1].result.tools.find(tool=>tool.name==='ds_report_issue')
    assert.deepEqual(reportTool.inputSchema.required,['id','issue_id','evidence'])
    assert.equal(JSON.parse(replies[2].result.content[0].text).verified,true)
    const text=JSON.parse(replies[3].result.content[0].text).text
    assert.equal(text,await read(sharedFile))
    assert.ok(text.endsWith(args.text))
    assert.equal(replies[4].error.code,-32602)
    assert.equal(replies[5].result.isError,true)
    const reported=JSON.parse(replies[6].result.content[0].text)
    assert.equal(reported.lane,lane)
    assert.equal(reported.id,job.id)
    assert.equal(reported.issue_id,'ISSUE-MCP-v1')
    success(await run('release',lane,job.id))
  }
})

test('PowerShell 中文路径、引号、多行，以及非 UTF-8 管道拒写', {skip:process.platform!=='win32'}, async t=>{
  const {root,run,read,write}=await fixture(t)
  const file='python/native_author/中文 物料.py'
  await write(handoff+'/FORWARD_TASK.md',dispatch({...forward,files:[file]}))
  success(await run('claim','forward',forward.id))
  const ps=command=>exec('pwsh',['-NoProfile','-NonInteractive','-Command',command],{cwd:root,timeout:12000})
  const command="node tools/ds.mjs write forward M020-v1 '"+file+"'"
  const input=JSON.stringify({text:'名称 = "保护标记"\n# $a 和 反斜线\\路径\n'})
  await ps(command+" '"+input+"'; exit $LASTEXITCODE")
  const payload=JSON.stringify({utf8:'中文',text:'追加中文\n'.repeat(120)})
  const pipe="'"+payload+"' | "+command.replace(' write ',' append ')+" --stdin; exit $LASTEXITCODE"
  await assert.rejects(ps('$OutputEncoding=[Text.Encoding]::ASCII; '+pipe),err=>err.stderr.includes('UTF-8'))
  assert.equal(await read(file),JSON.parse(input).text)
  await ps('$OutputEncoding=[Text.UTF8Encoding]::new($false); '+pipe)
  assert.equal(await read(file),JSON.parse(input).text+JSON.parse(payload).text)
})

test('交件返回本线下一张已解锁任务，保留 C 前置和领工写权', async t => {
  const {run,write,evidence,read} = await fixture(t)
  const gated = {...forward,id:'M003-ui',requires:['M099']}
  const next = {...forward,id:'M004-ui'}
  await write(handoff+'/FORWARD_TASK.md',dispatch(forward).replace(
    JSON.stringify([forward],null,2),JSON.stringify([forward,gated,next],null,2)))
  success(await run('claim','forward',forward.id))
  const sent = success(await run('submit','forward',forward.id,evidence))
  assert.deepEqual(sent.continuation,{action:'claim',lane:'forward',id:next.id,
    files:[sharedFile],blocked:[]})
  assert.equal(success(await run('next','forward')).active,null)
  success(await run('claim','forward',next.id))
  const done = success(await run('submit','forward',next.id,evidence))
  assert.equal(done.continuation.action,'wait')
  assert.deepEqual(done.continuation.blocked.map(job=>job.waiting),[['M099']])
  assert.equal(await read(handoff+'/DS_TO_CODEX.md'),'# 返修回执\n')
})

test('条件派工按已发布的关闭记录解锁，重新打开后继续等',async t=>{
  const {run,write,root}=await fixture(t)
  const issue='QA-WORKBENCH', other='QA-SCROLL'
  const gated={...forward,requires_closed:[issue,other],close_after_round:440}
  await write(handoff+'/FORWARD_TASK.md',dispatch(gated))
  await mkdir(join(root,'reports/codex'),{recursive:true})
  const previous='reports/codex/previous.json',latest='reports/codex/latest-review.json'
  const publish=(round,active,closed)=>write(latest,JSON.stringify({
    review_round:round,active_issue_ids:active,closed_issue_ids:closed,previous_index:previous}))
  await publish(440,[],[issue,other])
  rejected(await run('claim','forward',forward.id))
  await write(previous,JSON.stringify({review_round:441,active_issue_ids:[other],closed_issue_ids:[issue]}))
  await publish(442,[],[])
  assert.deepEqual(success(await run('next','forward')).options[0].waiting,[other])
  await publish(442,[],[other])
  assert.equal(success(await run('next','forward')).task,forward.id)
  await publish(443,[issue],[other])
  rejected(await run('claim','forward',forward.id))
})

test('两线恢复现有页首摘要并保留历史和正式回执', async t => {
  const { run, read, write, evidence } = await fixture(t)
  const marker = '<!-- ds-receipt-history -->'
  const heading = '## 历次交付（状态以记录当时为准）'
  for (const [lane, job, title, previous] of [
    ['forward', forward, '# 前向交接入口', '#### 曾被置顶的旧手工回执'],
    ['repair', repair, '# 返修交接入口', '#### 分界之后的旧手工回执'],
  ]) {
    const file = handoff + '/' + receipts[lane]
    const note = '## 本线接续备注\r\n\r\n当前安排需留在页首。'
    const header = title + '\r\n\r\n' + note + '\r\n\r\n'
    await write(file, lane === 'forward'
      ? previous + '\r\n\r\n' + header + marker + '\r\n' + heading + '\r\n\r\n旧回执正文\r\n'
      : header + '---\r\n\r\n' + previous + '\r\n')
    success(await run('claim', lane, job.id))
    success(await run('submit', lane, job.id, evidence))
    const page = await read(file)
    const [top, history] = page.split(marker)
    assert.ok(top.startsWith(title + '\r\n') || top.startsWith(title + '\n'))
    assert.ok(top.includes(note))
    assert.ok(top.includes('最近一次正式交件：[' + job.id))
    assert.ok(history.includes(previous))
    assert.equal(page.split(heading).length, 2)
    assert.ok(history.startsWith('\n' + heading + '\n\n<!-- ds-submit ' + lane + '/' + job.id + ' -->'))
    assert.equal(success(await run('receipt-index', lane)).changed, false)
  }
})

test('连续交件保留置顶备注，旧正文和重试不重复', async t => {
  const {run,read,write,evidence} = await fixture(t)
  const receipt = handoff+'/DS_TO_CODEX.md'
  const old = '# 历史记录\n旧中文段落\n'
  await write(receipt,old)
  assert.equal(success(await run('receipt-index','repair')).changed,true)
  assert.equal(success(await run('receipt-index','repair')).changed,false)
  const marker = '<!-- ds-receipt-history -->'
  const note = '本线备注：核对共享文件后接续。'
  await write(receipt,(await read(receipt)).replace(marker,note+'\n\n'+marker))
  for (const id of [repair.id,'QA-X-v2']) {
    await write(handoff+'/REPAIR_TASK.md',dispatch({...repair,id}))
    success(await run('claim','repair',id))
    success(await run('submit','repair',id,evidence))
    const page = await read(receipt)
    const [top,history] = page.split(marker)
    assert.ok(top.includes(note) && top.includes('最近一次正式交件：['+id))
    assert.ok(history.startsWith('\n## 历次交付（状态以记录当时为准）\n\n<!-- ds-submit repair/'+id+' -->'))
    assert.ok(history.endsWith(old))
    success(await run('submit','repair',id,evidence))
    assert.equal(await read(receipt),page)
  }
  const page = await read(receipt)
  assert.equal(page.split('<!-- ds-submit ').length-1,2)
  assert.equal(await read(handoff+'/SUBMISSION.md'),'# 前向回执\n')
})

test('B 发布前向候选，DS 按 C 签收解锁，重发同单不改派工', async t => {
  const f = await fixture(t,false)
  await f.write(schedule,'## M001 依赖\n- [ ] C 验收\n## M032 导出\n- [ ] C 验收\n')
  const job = {id:'M032-export',requires:['M001'],files:['tools/export_sample.py'],tests:['export roundtrip']}
  const add = () => exec(process.execPath,['tools/bc_dispatch.mjs','add','job.json'],{cwd:f.root})
  await f.write('job.json',JSON.stringify(job))
  assert.equal(JSON.parse((await add()).stdout).option.status,'dependency')
  assert.equal(success(await f.run('next','forward')).task,null)
  const before = await f.read(handoff+'/FORWARD_TASK.md')
  assert.equal(JSON.parse((await add()).stdout).published,false)
  assert.equal(before,await f.read(handoff+'/FORWARD_TASK.md'))
  await f.write(schedule,'## M001 依赖\n- [x] C 验收\n## M032 导出\n- [ ] C 验收\n')
  const next = success(await f.run('next','forward'))
  assert.equal(next.options.find(item => item.id===job.id).status,'ready')
  await f.write('job.json',JSON.stringify({...job,id:'M032-collision',files:[sharedFile]}))
  await assert.rejects(add(),/已派返修/)
  assert.equal(before,await f.read(handoff+'/FORWARD_TASK.md'))
})

test('回执已落盘后重提保留原事件时间，漂移的文件需先核对', async t => {
  const f = await fixture(t)
  await f.run('claim','repair',repair.id)
  const stateFile = 'reports/deepseek/watch/ds-work.json'
  const before = await f.read(stateFile)
  const sent = success(await f.run('submit','repair',repair.id,f.evidence))
  const receipt = await f.read(handoff+'/DS_TO_CODEX.md')
  await f.write(stateFile,before)
  const source = await f.read(sharedFile)
  await f.write(sharedFile,source+'changed')
  rejected(await f.run('submit','repair',repair.id,f.evidence))
  await f.write(sharedFile,source)
  const again = success(await f.run('submit','repair',repair.id,f.evidence))
  assert.equal(again.at,sent.at)
  assert.equal(await f.read(handoff+'/DS_TO_CODEX.md'),receipt)
})


test('交接钩子只在落盘并释放锁后执行一次，覆盖报障和正式交件',async t=>{
  const {root,run,write,evidence}=await fixture(t)
  await mkdir(join(root,'reports/codex/timeline'),{recursive:true})
  await mkdir(join(root,'tools/dsh_timeline'),{recursive:true})
  await write('reports/codex/timeline/codex-binding.json','{}')
  await write('tools/dsh_timeline/reverse.mjs',[
    "import fs from 'node:fs'",
    "export function afterCommit(e){",
    "const root='reports/deepseek/watch/'",
    "const state=JSON.parse(fs.readFileSync(root+'ds-work.json','utf8'))",
    "const key=e.lane+'/'+e.id",
    "const row=e.issue_id?state.issues[key+'/'+e.issue_id]:state.sent[key]",
    "return {...e,verified:row.at===e.at&&!fs.existsSync(root+'ds-work.lock')}",
    "}"
  ].join('\n'))
  success(await run('claim','forward',forward.id,sharedFile))
  const issue=['report_issue','forward',forward.id,'ISSUE-v1',evidence]
  assert.equal(success(await run(...issue)).verified,true)
  assert.equal(success(await run(...issue)).verified,undefined)
  const submit=['submit','forward',forward.id,evidence]
  assert.equal(success(await run(...submit)).verified,true)
  assert.equal(success(await run(...submit)).verified,undefined)
})

test('原会话决策与恢复：保留在手单，按领取版本答复，一次补投，旧问题失效',async t=>{
  const {root,write,run,read}=await fixture(t)
  await mkdir(join(root,'tools/dsh_timeline'),{recursive:true})
  for(const f of ['plugin.mjs','reverse.mjs'])await copyFile(join(tools,'dsh_timeline',f),join(root,'tools/dsh_timeline',f))
  const dir='reports/codex/timeline/'
  await mkdir(join(root,dir,'receipts'),{recursive:true})
  const claim=success(await run('claim','repair',repair.id,sharedFile))
  const input={question_id:'Q1',question:'保留哪个值？',blocker:'缺字段定义',options:['保留','移除'],recommendation:'保留'}
  const ask=(lane,req)=>run('ask_decision',lane,repair.id,JSON.stringify(req))
  rejected(await ask('forward',input))
  const q=success(await ask('repair',input))
  assert.equal(q.codexNotice.state,'disabled')
  assert.equal(success(await ask('repair',input)).key,q.key)
  rejected(await ask('repair',{...input,blocker:'变更'}))
  const reply={question_id:'Q1',key:q.key,answer:'保留',reason:'兼容旧包'}
  const answer=()=>run('answer_decision','repair',repair.id,JSON.stringify(reply))
  await write(dir+'codex-binding.json',JSON.stringify({thread:'other',root}))
  rejected(await answer())
  const thread='11111111-2222-3333-4444-555555555555'
  await write(dir+'codex-binding.json',JSON.stringify({thread,root}))
  const send=async (...args)=>JSON.parse((await exec(process.execPath,args,{cwd:root,env:{...process.env,CODEX_THREAD_ID:thread}})).stdout)
  const respond=()=>send('tools/ds.mjs','answer_decision','repair',repair.id,JSON.stringify(reply))
  assert.equal((await respond()).delivery.state,'awaiting-plugin')
  await write(dir+'host.json','{"answers":true}')
  const a=await respond(), rid=a.delivery.requestId
  assert.ok(a.delivery.queued)
  const status=success(await run('resume','repair'))
  assert.equal(status.active.since,claim.since)
  assert.deepEqual(status.active.files,claim.files)
  assert.equal(status.decisions[0].answer,'保留')
  assert.equal((await respond()).delivery.requestId,rid)
  const plugin=await import('../../tools/dsh_timeline/plugin.mjs')
  const rev=await import('../../tools/dsh_timeline/reverse.mjs')
  const ticket=JSON.parse(await read(dir+'inbox/'+rid+'.json'))
  assert.ok(plugin.note(ticket).includes('resume repair'))
  assert.ok(!plugin.note(ticket).includes(reply.reason))
  await write(dir+'receipts/'+rid+'.json','{"accepted":false}')
  assert.equal(rev.recover(root,{}).unresolved[0].state,'failed')
  assert.ok(rev.recover(root,{},rid).resume[0].queued)
  await write(dir+'receipts/'+rid+'.json','{"accepted":true}')
  assert.throws(()=>rev.recover(root,{},rid),/obsolete/)
  success(await run('release','repair',repair.id))
  success(await run('claim','repair',repair.id,sharedFile))
  assert.throws(()=>plugin.ticket(root,'repair','answer',q.key),/Stale/)
  assert.deepEqual(success(await run('resume','repair')).decisions,[])
  await assert.rejects(respond())
})

test('前向补单提醒复用前置，空位相同不重复，不改派工页',async t=>{
  const {root,write,read}=await fixture(t)
  const dir='reports/codex/timeline/'
  await mkdir(join(root,dir),{recursive:true})
  await write(dir+'codex-binding.json',JSON.stringify({thread:'11111111-2222-3333-4444-555555555555',root}))
  const rev=await import('../../tools/dsh_timeline/reverse.mjs')
  const page=handoff+'/FORWARD_TASK.md'
  const before=await read(page)
  let calls=0
  const send=()=>{calls++;return 'mock'}
  await write(schedule,(await read(schedule))+'\n## M021 独立\n- 前置：M001。\n- [ ] C 验收\n## M022 等待\n- 前置：M021。\n- [ ] C 验收\n')
  const r=rev.signalRefill(root,send)
  assert.deepEqual(r.candidates,['M021'])
  assert.deepEqual(r.waiting,[{id:'M022',waiting:['M021']}])
  assert.equal(r.needed,2)
  assert.equal(rev.signalRefill(root,send).notice.state,'queued')
  assert.equal(calls,1)
  assert.equal(await read(page),before)
})
