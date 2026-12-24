// Проверка страницы в браузере: node smoke.js /полный/путь/index.html [папка для снимков]
const {chromium}=require('playwright');
(async()=>{
  const file=process.argv[2],shots=process.argv[3],b=await chromium.launch(),p=await b.newPage({viewport:{width:390,height:844}}),errs=[];
  const ok=(n,v)=>{console.log((v?'ок      ':'ОШИБКА  ')+n);if(!v)errs.push(n)};
  p.on('pageerror',e=>errs.push(e.message));p.on('dialog',d=>d.accept());
  await p.route(/^https?:/,r=>r.abort());await p.goto('file://'+file);
  for(const t of await p.evaluate(()=>TABS.map(x=>x[0]))){
    await p.evaluate(t=>go(t),t);await p.waitForTimeout(60);
    ok('вкладка '+t,(await p.innerText('#app')).length>40);
    if(shots)await p.screenshot({path:`${shots}/${t}.png`});
  }
  await p.evaluate(()=>go('oral75'));await p.fill('#osetin','3-5, 40');await p.click('#osetok');
  ok('набор устных 3-5, 40',(await p.evaluate(()=>[...document.querySelectorAll('.list [data-oid]')].map(x=>x.dataset.oid).join()))==='3,4,5,40');
  const mock=async n=>{await p.evaluate(()=>go('exam'));await p.click('#eg');
    await p.evaluate(n=>{session.ids.forEach((id,k)=>{const q=QI(id);session.ans[id]=k<n?q.c.slice():[]});render()},n);
    await p.click('#send');return p.evaluate(()=>[document.querySelector('.panel h2').innerText,!!document.getElementById('oral')])};
  let r=await mock(14);ok('экзамен 14: билета нет',r[0].includes('14 из 20')&&!r[1]);
  await p.click('.qtopic [data-q]');await p.click('#back');ok('«Почитать тему» и назад',(await p.innerText('.panel h2')).includes('14 из 20'));
  r=await mock(15);ok('экзамен 15: билет есть',r[0].includes('15 из 20')&&r[1]);
  await p.evaluate(()=>go('tests'));await p.click('#tgo');await p.click('.qo');await p.click('#chk');ok('тест: проверка ответа',await p.isVisible('.verdict'));
  console.log('Ошибок:',errs.length,errs);await b.close();process.exit(errs.length?1:0);
})();
