// Disposable credentials only. No broker queue or administrator process.
import assert from 'node:assert/strict'
import {createHash,generateKeyPairSync,randomBytes,sign} from 'node:crypto'
import {mkdtempSync,mkdirSync,writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {test} from 'node:test'
import {canonicalV2,loadOwnerPublicKeys,verifyOwnerApprovalV2} from './owner-record.mjs'

const encode=b=>b.toString('base64url')
const hash=x=>createHash('sha256').update(x).digest()
const request={step:'admin-run',target:'admin-request:12345678:'+'a'.repeat(64),question:'Run this request?'}
function fixture() {
  const dir=mkdtempSync(join(tmpdir(),'passkey-guard-'))
  const releases=join(dir,'passkey-admin-releases')
  mkdirSync(releases)
  const pair=generateKeyPairSync('ec',{namedCurve:'prime256v1'})
  const id=encode(randomBytes(32)), now=Date.now(), rp='approve.invalid'
  const pin={purpose:'admin',rp,id,spki:encode(pair.publicKey.export({type:'spki',format:'der'}))}
  const pinPath=join(dir,'passkey-admin-v1.json')
  writeFileSync(join(dir,'keys.json'),'{}')
  writeFileSync(pinPath,JSON.stringify(pin))
  const verify=(rec,req=request)=>verifyOwnerApprovalV2(rec,req,{
    agent:'codex',now,publicKeys:loadOwnerPublicKeys({path:join(dir,'keys.json')})}).ok
  function receipt({flags=5,crossOrigin=false,ttl=120000,release=true,origin='https://'+rp,
    key=pair.privateKey,changes={}}={}){
    const handle=encode(randomBytes(32))
    const rec={v:1,id:handle,kind:'typed',msg_ref:'phone:'+handle,risk:'hard_line',words:'run',
      scope:{steps:[request.step],targets:[request.target]},key_id:'passkey-admin-v1',
      question:request.question,preview_sha256:'b'.repeat(64),said_at:new Date(now).toISOString(),
      expires_at:new Date(now+ttl).toISOString(),...changes}
    const canonical=canonicalV2(rec)
    const challenge=encode(hash(Buffer.concat([Buffer.from('pc-passkey-v1\0'),canonical])))
    const client=Buffer.from(JSON.stringify({type:'webauthn.get',challenge,origin,crossOrigin}))
    const auth=Buffer.concat([hash(rp),Buffer.from([flags,0,0,0,0])])
    const signature=sign('sha256',Buffer.concat([auth,hash(client)]),key)
    const envelope=Buffer.from(JSON.stringify({id,auth:encode(auth),client:encode(client),signature:encode(signature)}))
    rec.sig=envelope.toString('base64')
    if(release)writeFileSync(join(releases,handle),hash(Buffer.concat([canonical,Buffer.from([0]),envelope])))
    return rec
  }
  return {verify,receipt,pinPath,pin,dir}
}

test('admin passkey is limited to one specific typed request, with irreversible holds preserved',()=>{
  const {receipt,verify}=fixture()
  const rec=receipt({flags:29})
  assert.ok(verify(rec))
  assert.ok(!verify(rec,{...request,step:'send-email'}))
  assert.ok(!verify(rec,{...request,hard_line:'unrecoverable-delete'}))
  assert.ok(!verify(rec,{...request,question:'A different ask'}))
  for(const changes of [{words:'send'},{risk:'low'},{scope:{steps:[request.step],targets:[request.target,'other']}}])
    assert.ok(!verify(receipt({changes})))
})
test('admin passkey validates release, credential, user verification, origin and deadline',()=>{
  const {receipt,verify,pinPath,pin,dir}=fixture()
  for(const options of [{flags:4},{flags:1},{flags:21},{crossOrigin:true},{ttl:120001},{ttl:0},
    {origin:'https://other.invalid'},{release:false},{key:generateKeyPairSync('ec',{namedCurve:'prime256v1'}).privateKey}])
    assert.ok(!verify(receipt(options)))
  writeFileSync(pinPath,JSON.stringify({...pin,purpose:'mail'}))
  assert.ok(!verify(receipt()))
  writeFileSync(pinPath,JSON.stringify(pin))
  writeFileSync(join(dir,'keys.json'),'not valid JSON')
  assert.ok(!verify(receipt()))
})
