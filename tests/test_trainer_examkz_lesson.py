import subprocess
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "page/static/js/trainer/lesson-examkz.js"


def test_examkz_checks_saved_values_and_live_results():
    code = """
    const assert = require('node:assert/strict');
    const pulp = {id:'pulp', fill_metric:'lum', fill_on:145, fill_off:130};
    const signal = {id:'signal', out:{kind:'holding', address:100}};
    const pair = {tol_angle: 12};
    const result = {alive:true, zones:[{id:'pulp', fill:1, bit:0}]};
    let saved = true, value = 0;
    global.MV = {states:{train:{result}}};
    global.window = {TRAINER_UI:{cam:() => ({zones:[pulp,signal]}), saved:() => saved, CAM:'train'},
                     TRAINER_SHAFTS:{pairCfg:() => pair}, TRAINER_LESSONS:{}};
    global.fetch = async () => ({ok:true, json:async () => ({registers:[{kind:'holding',address:100,value}]})});
    require(process.argv[1]);
    const [, full, empty, plc, plcEmpty, shafts, finish] = window.TRAINER_LESSONS.examkz.steps;
    const ctx = {sinceClip:5};
    assert.equal(full.done(ctx),true);
    result.zones[0].bit = 1;
    assert.equal(full.done(ctx),false);
    result.zones[0].fill = 0;
    assert.equal(empty.done(ctx),true);
    saved = false;
    assert.equal(empty.done(ctx),false);
    assert.equal(shafts.done(),false);
    saved = true;
    const tick = () => new Promise(setImmediate);
    (async () => {
      assert.equal(plc.done(),false);
      await tick();
      value = 1;
      assert.equal(plc.done(),false);
      await tick();
      assert.equal(plc.done(),true);
      plcEmpty.enter();
      assert.equal(plcEmpty.done(),false);
      await tick();
      assert.equal(plcEmpty.done(),false);
      await tick();
      value = 0;
      assert.equal(plcEmpty.done(),false);
      await tick();
      assert.equal(plcEmpty.done(),true);
      assert.equal(shafts.done(),true);
      assert.equal(finish.finish,true);
    })().catch((error) => { console.error(error); process.exitCode = 1; });
    """
    subprocess.run(["node", "-e", code, str(JS)], check=True)

def test_examkz_ignores_both_previous_practice_keys():
    code = """
    const assert = require('node:assert/strict');
    global.window = {};
    require(process.argv[1]);
    const old = {
      mvs_trainer_done_examkz: 'passed',
      mvs_trainer_practice_examkz: 'passed',
      mvs_trainer_test_examkz: '{"passed":true}',
      mvs_trainer_done_exam: 'passed',
    };
    const storage = {getItem: (key) => old[key] ?? null};
    const progress = window.TRAINER_QUIZ.progress;
    assert.deepEqual(progress('examkz', storage), {test:{passed:true}, practice:false});
    assert.equal(progress('exam', storage).practice,true);
    old.mvs_trainer_practice_examkz_v2 = 'passed';
    assert.equal(progress('examkz', storage).practice,true);
    """
    subprocess.run(["node", "-e", code, str(JS.with_name("quiz.js"))], check=True)
