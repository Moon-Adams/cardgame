import assert from 'node:assert/strict'
import {execFile} from 'node:child_process'
import {copyFile, mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises'
import {join} from 'node:path'
import {test} from 'node:test'
import {fileURLToPath} from 'node:url'
import {promisify} from 'node:util'

const exec = promisify(execFile)
const project = fileURLToPath(new URL('../../', import.meta.url))
const handoff = 'cooperation_doc/llm-handoff'
const schedule = handoff + '/full_schedule/M04.md'
const forward = handoff + '/FORWARD_TASK.md'

test('等待候选显示未签前置，签收后可由 DS 按正式派工领用', async t => {
  const root = await mkdtemp(join(project, 'reports/codex/bc-dispatch-'))
  t.after(() => rm(root, {recursive:true,force:true}))
  await mkdir(join(root, 'tools'))
  await mkdir(join(root, handoff, 'full_schedule'), {recursive:true})
  for (const tool of ['bc_dispatch.mjs', 'ds.mjs', 'ds_text.mjs']) {
    await copyFile(join(project, 'tools', tool), join(root, 'tools', tool))
  }
  const write = (path, text) => writeFile(join(root, path), text, 'utf8')
  const publishSchedule = signed => write(schedule, [
    '## M033 作者开局', '- [x] DS 交付', '- [' + (signed ? 'x' : ' ') + '] C 验收',
    '## M036 同设备模拟器', '- 前置：M033。', '- [ ] C 验收',
    '## M038 干净机验收', '- [x] DS 交付', '- [ ] C 验收',
    '',
  ].join('\n'))
  const emptyDispatch = '\x60\x60\x60ds-tasks\n[]\n\x60\x60\x60\n'
  await write(forward, emptyDispatch)
  await write(handoff + '/REPAIR_TASK.md', emptyDispatch)
  await publishSchedule(false)
  const run = async (tool, ...args) => {
    const {stdout} = await exec(process.execPath, ['tools/' + tool + '.mjs', ...args], {cwd:root})
    return JSON.parse(stdout)
  }

  const blocked = await run('bc_dispatch', 'list')
  assert.deepEqual(blocked.candidates, [])
  assert.deepEqual(blocked.waiting_candidates, [{id:'M036',waiting:['M033']}])
  assert.equal(await readFile(join(root, forward), 'utf8'), emptyDispatch)

  await publishSchedule(true)
  const unlocked = await run('bc_dispatch', 'list')
  assert.deepEqual(unlocked.candidates, ['M036'])
  assert.deepEqual(unlocked.waiting_candidates, [])
  await publishSchedule(false)
  const job = {id:'M036-PLAYER-BRIDGE-v1',requires:['M033'],
    files:['python/native_author/player_bridge.py','tests/native_author/test_player_bridge.py'],
    tests:['actual player session opens from a selected seat']}
  await write('job.json', JSON.stringify(job))
  const added = await run('bc_dispatch', 'add', 'job.json')
  assert.deepEqual(added.option.waiting, ['M033'])
  assert.equal((await run('ds', 'next', 'forward')).task, null)
  await publishSchedule(true)
  const next = await run('ds', 'next', 'forward')
  assert.equal(next.task, job.id)
  assert.equal(next.options[0].status, 'ready')
})
