// Download unmodified third-party files, verify original Git blob SHA, then use the real parser.
// Node 20+ and the project's existing TypeScript dev dependency are required.
import ts from 'typescript';
import {readFile,mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,dirname} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
const root=dirname(dirname(fileURLToPath(import.meta.url))), tmp=await mkdtemp(join(tmpdir(),'bogush-import-'));
const tests=[
 ['Python CSV','tltaylor1/anki-decks','main','python/python.csv','fdf88fab7949e204d5968beb5fe0b9a99e2b6068',127],
 ['React JSON','choisara2020/Flashcards-App','main','data/db.json','85f2d9fc5a6ed8a18aeb9ec1f3e60685ce786fd9',8],
 ['Anki export TXT','zashaweinberg/ZashaGermanVocabulary','main','with-duplicates-2026-01-07-exported-decks.txt','c69ca3e8344369b338975ac244e5de637baeea0a',null],
 ['German TSV','zashaweinberg/ZashaGermanVocabulary','main','deutsch-woerter.tsv','287652dcc23b990fea98824bf8d5f314334cf2bd',3205],
 ['TechVoc TSV','bastienchassagnol/TechVoc','master','data/anki/techvoc.tsv','1f55c1c7db207c7376a754bc25c3edb882b966dc',null],
 ['Anki to Quizlet TSV','MuhsinunC/Anki-to-Quizlet','main','tsvs/AnKingLolnotacopEtcBoards and Beyond MicroVirus Structure BB.tsv','d933de7ec199f8cbe64a1bc4c830e8d3bea0313d',33],
 ['Quizlet TXT','dchen327/quizlet-scatter','master','quizlet.txt','6e5118e45347f62bc5451810444811e8d32c5957',281],
 ['Markdown headings','nx10/md2anki','master','example/Example.md','e597172225691155d74fead41f8f14d5593f84d4',null],
 ['AWS Q&A','ChathurangaVKD/AWS-Certified-Solutions-Architect-Associate-SAA-C03','main','14-Practice/FLASHCARDS.md','0f8d830c5c8755469e7690071aaf43c2088bbf75',27],
 ['Data Science questions','rbackupX/QuestionBank','master','120-Data-Science-Interview-Questions.md','8ccd340d2ed0d594ded86fa7a74a2119926629b3',null],
];
let failures=0;
try{
 for(const file of ['parser','mathMarkup','fileFormats']){const source=await readFile(join(root,'src',file+'.ts'),'utf8');const compiled=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;await writeFile(join(tmp,file+'.js'),compiled);}
 await writeFile(join(tmp,'package.json'),'{"type":"commonjs"}');const {default:parser}=await import(pathToFileURL(join(tmp,'fileFormats.js')).href);
 for(const [name,repo,branch,path,expectedSha,expectedCount] of tests){try{const url=`https://raw.githubusercontent.com/${repo}/${branch}/${path.split('/').map(encodeURIComponent).join('/')}`;const response=await fetch(url,{signal:AbortSignal.timeout(30000)});if(!response.ok)throw Error('HTTP '+response.status);const bytes=Buffer.from(await response.arrayBuffer());const sha=createHash('sha1').update(`blob ${bytes.length}\0`).update(bytes).digest('hex');if(sha!==expectedSha){throw Error(`Source changed: ${sha}; inspect the updated external file before comparison`);}const result=parser.parseCardFile(new TextDecoder('utf-8',{fatal:true}).decode(bytes),path.split('.').pop());if(!result.pairs.length||(expectedCount!==null&&result.pairs.length!==expectedCount))throw Error(`Unexpected card count: ${result.pairs.length}; expected ${expectedCount??'>0'}`);console.log(`OK ${name}: ${result.pairs.length} cards, ${result.warnings.length} warnings`);for(const w of result.warnings.slice(0,3))console.log('  '+w);}catch(e){failures++;console.error('FAIL '+name+': '+e.message);}}
}finally{await rm(tmp,{recursive:true,force:true});}
if(failures)process.exitCode=1;
