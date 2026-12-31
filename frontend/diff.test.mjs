import {strict as assert} from 'node:assert'
import {changes} from './src/changes.ts'

function check(a,b){
  const result=changes(a,b)
  const plain=side=>side.filter(p=>!p.changed).map(p=>p.text).join('')
  const [left,right]=result.sides
  assert.equal(left.map(p=>p.text).join(''),a)
  assert.equal(right.map(p=>p.text).join(''),b)
  assert.equal(plain(left),plain(right))
  for(const side of result.sides){
    assert.ok(side.every((p,i)=>p.text.length>0&&(!i||p.changed!==side[i-1].changed)))
  }
  return result
}
const example=check('排期 7 天，保留 OCR。','排期 3 天，移除 OCR。')
assert.equal(example.sides[0].filter(p=>p.changed).map(p=>p.text).join(''),'7保留')
assert.equal(example.sides[1].filter(p=>p.changed).map(p=>p.text).join(''),'3移除')
const samples=['','\n','\r\n','A\nB\nC\n','🌠 / 🧑🏽‍💻','星星\n**文字**\n','<b>source</b>','é','a'.repeat(100)]
for(const a of samples)for(const b of samples)check(a,b)
let seed=220
function generate(){
  let str=''
  for(let i=0;i<7;i++){
    seed=(Math.imul(seed,1664525)+1013904223)>>>0
    str+=samples[seed%samples.length]
  }
  return str
}
for(let i=0;i<250;i++)check(generate(),generate())
assert.ok(check('很长的原文\n'.repeat(4000),'很长的改文\n'.repeat(4000)).coarse)
assert.ok(check('旧'.repeat(220000),'新'.repeat(210000)).coarse)
console.log('OK Chinese text, Unicode, identical spans, arbitrary line endings and large-input fallback')
