const fs=require('node:fs'),path=require('node:path'),{spawnSync}=require('node:child_process');
const root=path.resolve(__dirname,'..');
const modulePath=process.env.BOOKBRIDGE_TEST_MODULES||require.resolve('jsdom');
const files=fs.readdirSync(__dirname).filter(f=>f.endsWith('_dom.cjs')).sort().map(f=>path.join(__dirname,f));
if(!files.length)throw Error('No DOM tests found');
const result=spawnSync(process.execPath,['--test','--test-concurrency=2',...files],{cwd:root,stdio:'inherit',env:{...process.env,BOOKBRIDGE_TEST_MODULES:modulePath}});
if(result.error)throw result.error;
process.exit(result.status??1);
