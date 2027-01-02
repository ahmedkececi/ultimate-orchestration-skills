// No caches. Even a navigation to Chat needs a fresh device check.
let lang;  // The language chosen in the app, once the computer has named it.
const local = (en,tr) => (lang || self.navigator.language).toLowerCase().startsWith("tr") ? tr : en;
self.addEventListener("fetch",event=>{
  if (event.request.mode!=="navigate") return;
  event.respondWith(fetch(event.request).then(response=>{
    if (response.status>=500) throw Error();
    return response;
  }).catch(()=>new Response(
    `<!doctype html><html lang="${local("en","tr")}"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Quebee</title>
    <style>
    body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.5 system-ui,sans-serif;background:#f2f4f8;color:#131a26}
    main{max-width:24rem;margin:1rem;padding:2rem;text-align:center;background:white;border-radius:16px}
    h1{font-size:1.3rem;margin:0}a{display:inline-block;padding:.7rem 1.4rem;border-radius:10px;background:#185ac5;color:white;text-decoration:none}
    @media(prefers-color-scheme:dark){body{background:#0d0f13;color:#f3f5f8}main{background:#16191f}a{background:#80bcff;color:#131a26}}
    </style><main><h1>${local("The computer cannot be reached","Bilgisayara ulaşılamıyor")}</h1>
    <p>${local("The computer may be asleep or off. Tailscale may be off on the computer or this phone.",
               "Bilgisayar uyku modunda veya kapalı olabilir. Bilgisayarda ya da bu telefonda Tailscale kapalı olabilir.")}</p>
    <a href="">${local("Try again","Tekrar dene")}</a></main>`,
    {headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"}})));
});

async function request(path,options={}) {
  const response=await fetch(path,{credentials:"same-origin",cache:"no-store",redirect:"error",...options});
  const result=await response.json().catch(()=>({}));
  if (!response.ok) throw Error(result.error ? local(result.error.en,result.error.tr) : "HTTP "+response.status);
  return result;
}
async function subscribe(replacement) {
  const {key}=await request("/push");
  const bytes=Uint8Array.from(atob(key.replace(/-/g,"+").replace(/_/g,"/")),c=>c.charCodeAt(0));
  const manager=self.registration.pushManager;
  let subscription=replacement || await manager.getSubscription();
  if (subscription) {
    const old=new Uint8Array(subscription.options.applicationServerKey);
    if (old.length!==bytes.length || !bytes.every((v,i)=>old[i]===v)) {
      await subscription.unsubscribe();
      subscription=null;
    }
  }
  if (!subscription) subscription=await manager.subscribe({userVisibleOnly:true,applicationServerKey:bytes});
  await request("/push",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({endpoint:subscription.endpoint})});
}
self.addEventListener("pushsubscriptionchange",event=>event.waitUntil(subscribe(event.newSubscription)));
self.addEventListener("message",event=>{
  if (event.data==="subscribe") event.waitUntil(subscribe().then(()=>event.ports[0].postMessage(true),
    err=>event.ports[0].postMessage(err.message)));
});

async function display(notice) {
  // iPhone has no buttons in web notices. There a tap opens the question in Chat.
  const options=notice.options || [], fits=options.length<=(self.Notification?.maxActions || 0);
  const labels=notice.approval ? {Allow:local("Allow","İzin ver"),No:local("No","Hayır")}
    : {"My own chat":local("My own chat","Kendi sohbetim"),"Keep this manager":local("Keep this manager","Bu yönetici kalsın")};
  const tag=notice.title ? "qb-"+(notice.project || "last") : "quebee-fallback";
  // iPhone keeps an older notice with the same tag beside the new one (webkit.org/b/258922).
  try { for (const old of await self.registration.getNotifications({tag})) old.close() } catch {}
  return self.registration.showNotification(notice.title || "Quebee",{
    body:notice.body || local("Quebee has news for you","Quebee'den haber var"),tag,silent:Boolean(notice.shown),
    data:{project:notice.project || "last",question:notice.question,options,labels,lang},
    actions:fits ? options.map((title,i)=>({action:String(i),title:labels?.[title] || title})) : [],
    icon:notice.title ? "/quebee-192.png" : undefined});
}
async function show() {
  let news;
  const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),12000);
  try { news=await request("/notice",{signal:controller.signal}) } catch {} finally { clearTimeout(timer) }
  lang=news?.lang || lang;
  const notices=news?.notices || (news?.title ? [news] : []);
  // Always display something, including when another push already fetched the notices.
  if (!notices.length) return display({});
  await Promise.all(notices.map(display));
}
self.addEventListener("push",event=>event.waitUntil(show()));

async function inChat(client,project) {
  if (project==="last") return false;
  const direct=client.url?.endsWith("/?chat="+project);
  if (!client.postMessage) return direct;
  const {port1,port2}=new MessageChannel();
  return new Promise(resolve=>{
    const timer=setTimeout(()=>finish(direct),300);
    function finish(match) {
      clearTimeout(timer);
      port1.close();
      resolve(match);
    }
    port1.onmessage=event=>finish(event.data===true);
    try { client.postMessage({type:"quebee-chat",project},[port2]) } catch { finish(direct) }
  });
}
self.addEventListener("notificationclick",event=>{
  event.notification.close();
  const {project,question,options,labels,lang:spoken}=event.notification.data, text=options[event.action || -1];
  lang=spoken || lang;  // The worker may have been restarted since then.
  const target="/?chat="+encodeURIComponent(project);
  const open=()=>self.clients.matchAll({type:"window",includeUncontrolled:true}).then(async windows=>{
    const matches=await Promise.all(windows.map(client=>inChat(client,project)));
    const index=matches.indexOf(true);
    if (index!==-1) return windows[index].focus();
    const client=windows[0];
    if (client) {
      const opened=await client.navigate(target).catch(()=>null);
      if (opened) return opened.focus();
    }
    return self.clients.openWindow(target);
  });
  if (text===undefined) return event.waitUntil(open());
  const result=(body,silent)=>self.registration.showNotification(event.notification.title,{
    body,silent,data:{project,options:[],lang},icon:"/quebee-192.png"});
  event.waitUntil(request("/p/"+project+"/relay",{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({action:"answer",to:question,text})}).then(
      ()=>result(local("Your answer was sent: ","Yanıtın gönderildi: ")+(labels?.[text] || text),true),
      ()=>result(local("Your answer was not sent. Tap to open the chat.","Yanıtın gönderilmedi. Sohbeti açmak için dokun."),false)));
});
