// Narrow WebAuthn assertion profile for a separately pinned owner credential.
// No registration response can change broker trust.
import {createHash,createPublicKey,randomBytes,verify} from 'node:crypto';
const hash=b=>createHash('sha256').update(b).digest();
function check(ok){if(!ok)throw Error('Passkey check failed')}
function bytes(s,max=2048){
  check(typeof s==='string'&&s.length>0&&s.length<=max);
  const b=Buffer.from(s,'base64url');
  check(b.toString('base64url')===s);
  return b;
}
function keyFor(pin){
  const url=new URL(pin.origin);
  check(url.protocol==='https:'&&url.origin===pin.origin&&url.hostname.includes('.'));
  bytes(pin.id,1366);
  const key=createPublicKey({key:bytes(pin.spki,256),type:'spki',format:'der'});
  check(key.asymmetricKeyType==='ec'&&key.asymmetricKeyDetails.namedCurve==='prime256v1');
  return key;
}
function approvedKeys(config){
  const pins=Array.isArray(config)?config:[config];
  check(pins.length>=1&&pins.length<=2);
  for(const pin of pins){
    check(pin.origin===pins[0].origin);
    const key=keyFor(pin);
    check(key.export({type:'spki',format:'der'}).toString('base64url')===pin.spki);
  }
  for(const field of ['id','spki'])check(new Set(pins.map(p=>p[field])).size===pins.length);
  return pins;
}
function challenge(pins,record,digest){
  const roster=pins.map(p=>[p.id,p.spki]).sort(([a],[b])=>a<b?-1:a>b?1:0);
  return hash(JSON.stringify(['approve-pc-v2',pins[0].origin,roster,digest,record.id,record.expires_at])).toString('base64url');
}
export function validAssertion(config,record,digest,now){
  try{
    const pins=approvedKeys(config);
    const pin=pins.find(p=>p.id===record.credential);
    check(pin);
    const key=keyFor(pin);
    const end=Date.parse(record.expires_at);
    check(record.kind==='passkey'&&record.credential===pin.id&&bytes(record.id).length===32&&
      Number.isSafeInteger(now)&&now<end&&end<=now+90000&&new Date(end).toISOString()===record.expires_at);
    const raw=bytes(record.clientDataJSON,4096);
    const client=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw));
    check(client.type==='webauthn.get'&&client.origin===pin.origin&&
      (client.crossOrigin===false||client.crossOrigin===undefined)&&client.topOrigin===undefined&&
      client.challenge===challenge(pins,record,digest));
    const auth=bytes(record.authenticatorData,64);
    check(auth.length===37&&auth.subarray(0,32).equals(hash(new URL(pin.origin).hostname)));
    const flags=auth[32];
    check((flags&0xe7)===5&&(!(flags&16)||(flags&8)));
    return verify('sha256',Buffer.concat([auth,hash(raw)]),key,bytes(record.signature,128));
  }catch{return false}
}
export function passkeyDesk(origin,config,now=Date.now){
  const pins=approvedKeys(structuredClone(config));
  check(origin===pins[0].origin);
  const pending=new Map();
  return {
    start(r){
      check(r.kind==='admin'&&r.expiresAt>now());
      for(const [id,p] of pending)if(p.end<=now())pending.delete(id);
      check(pending.size<256||pending.has(r.id));
      const end=Math.min(now()+90000,r.expiresAt);
      const rec={kind:'passkey',id:randomBytes(32).toString('base64url'),expires_at:new Date(end).toISOString()};
      pending.set(r.id,{rec,end,digest:r.requestSha256});
      return {challenge:challenge(pins,rec,r.requestSha256),rpId:new URL(origin).hostname,
        userVerification:'required',timeout:end-now(),allowCredentials:pins.map(p=>({type:'public-key',id:p.id}))};
    },
    finish(r,{id,clientDataJSON,authenticatorData,signature}){
      const p=pending.get(r.id);
      pending.delete(r.id);
      check(p&&r.kind==='admin'&&p.digest===r.requestSha256);
      const record={...p.rec,credential:id,clientDataJSON,authenticatorData,signature};
      check(validAssertion(pins,record,p.digest,now()));
      return record;
    }
  };
}
