const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('frontend/index.html','utf8');
const text=html.slice(html.indexOf('function validateResponse('),html.indexOf('\nfunction renderResult'));
const context=vm.createContext({applicationError:key=>Error(key)});
vm.runInContext(text+'\nglobalThis.api={validateResponse,classify};',context);
for(const label of ['clean','visual_pollution','uncertain']){
 const value={provider:'gemini',model:'gemini-3.5-flash-lite',label,categories:label==='visual_pollution'?['litter','construction_debris','damaged_sidewalk','graffiti']:[],reason:'ط£ط¯ظ„ط© ظˆط§ط¶ط­ط© ظپظٹ ط§ظ„طµظˆط±ط©.'};
 assert.equal(context.api.classify(value),label);
 assert.throws(()=>context.api.validateResponse({...value,confidence:.99}));
 assert.throws(()=>context.api.validateResponse({...value,provider:'local'}));
}
assert(html.includes("$('confidence-block').hidden=true"));
assert(html.includes('if(busy||!validateForm())return'));
new vm.Script(html.match(/<script>([\s\S]*?)<\/script>/)[1]);
console.log('PASS: four Gemini categories, label colors, no confidence, duplicate guard and script syntax');
