import sys; sys.path.insert(0,'.')
import webagent as w, threading, http.server, turnctl, time, json, cloud, atexit
w.EXTRA=["--headless=new"]; atexit.register(w.stop)   # no window on the screen, and none left behind when a check fails
R=w.site_rule; T="find a laptop stand under 5000 rupees on Daraz"
assert R("https://www.daraz.lk/catalog/?q=stand",T)=="" and R("https://evil.com",T)=="ask" and "payment" in R("https://www.daraz.lk/checkout",T) and "bank" in R("https://mybank.lk","open mybank") and R("http://192.168.1.1",T).startswith("that's") and R("file:///c:/x",T) and R("http://localhost:47821",T)
C=w.click_rule; assert C("Buy Now",T)=="never" and C("Sign in",T)=="never" and C("Post comment",T)=="ask" and C("Next page",T)=="" and C("Accept all cookies",T)=="ask"
Y=w.type_rule; assert Y("Password","password","x") and Y("Card number","text","4111") and Y("Search","text","4111 1111 1111 1111") and not Y("Search","search","laptop stand")
PAGE="""<title>Shop</title><h1>Daraz test</h1><form action='/s'><input name=q placeholder='Search products'></form><button onclick="document.title='bought'">Buy now</button><input type=password placeholder=Password><button onclick="document.body.append('CLICKED')">Next page</button><select><option>Low price</option><option>High price</option></select><a href='http://127.0.0.1:9/checkout'>Go</a>"""
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def do_GET(s):
        if s.path.startswith('/s?'): time.sleep(1.5)   # a slow shop: the old page must not be read as the results
        b=(PAGE if not s.path.startswith('/s?') else "<title>Results</title>Stand A Rs 3,200<br>Stand B Rs 4,900 for "+s.path).encode(); s.send_response(200); s.send_header('Content-Type','text/html'); s.end_headers(); s.wfile.write(b)
srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),H); threading.Thread(target=srv.serve_forever,daemon=True).start(); U=f"http://127.0.0.1:{srv.server_port}/"
real=w.site_rule; w.site_rule=lambda u,t: "" if u.startswith(U) else real(u,t)   # the test shop lives on this PC
cdp=w._cdp; sent=[]; w._cdp=lambda m,*a,**k:(sent.append(m),cdp(m,*a,**k))[1]
t=time.time(); w._start(); assert "Emulation.setFocusEmulationEnabled" in sent; print("chrome up",round(time.time()-t,1))
print(w.act({"action":"open","text":U},{},T)); p=w.look(); E={e['label']:e['n'] for e in p['els']}; print(E)
print(w.act({"action":"click","target":E['Buy now']},p,T)); print(w.act({"action":"type","target":E['Password'],"text":"abc"},p,T)); print(w.act({"action":"click","target":E['Go']},p,T))
print(w.act({"action":"click","target":E['Next page']},p,T)); print(w.act({"action":"choose","target":next(e['n'] for e in p['els'] if e['tag']=='select'),"text":"high"},p,T))
q=w.look(); assert "CLICKED" in q['text'] and q['title']=="Shop"
# the whole loop with a scripted model
S=iter([{"action":"open","text":U},{"action":"type","target":E['Search products'],"text":"laptop stand","enter":True},{"action":"done","text":"Stand A is 3,200 rupees."}]); seen=[]
cloud.ask_json=lambda pr,**k:(seen.append(pr),next(S))[1]
print(w.do_on_website(T)); assert "Rs 3,200" in seen[-1] and "/s?q=laptop+stand" in seen[-1]
w.stop(); time.sleep(1); print("closed",w._s["proc"] is None, "total",round(time.time()-t,1))
