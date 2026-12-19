p = 'frontend/index.html'
s = open(p, encoding='utf-8').read()

def rep(old, new):
    global s
    assert s.count(old) == 1, 'Khong tim thay doan can sua: ' + old[:50]
    s = s.replace(old, new)

# 1) CSS cho nut dang dang link
rep('#app{display:none}',
    '.link{background:none;border:0;color:var(--brand);padding:0;font-weight:600;text-decoration:underline}\n#app{display:none}')

# 2) Thay toan bo khoi dang nhap bang 3 man hinh: dang nhap, dang ky, xac nhan
a = s.index('<div id="login" hidden>')
b = s.index('<div id="app">')
s = s[:a] + '''<div id="login" hidden>
  <div class="card">
    <div id="vLogin">
      <h2 style="font-size:1.5rem">Đăng nhập</h2>
      <label for="user">Tên đăng nhập</label>
      <input type="text" id="user" autocomplete="username">
      <label for="pass">Mật khẩu</label>
      <input type="password" id="pass" autocomplete="current-password">
      <button id="loginBtn">Đăng nhập</button>
      <p class="hint" style="margin-top:16px">Chưa có tài khoản? <button type="button" class="link" id="toReg">Đăng ký</button></p>
    </div>
    <div id="vReg" hidden>
      <h2 style="font-size:1.5rem">Đăng ký tài khoản</h2>
      <label for="ruser">Email (dùng làm tên đăng nhập)</label>
      <input type="text" id="ruser" autocomplete="email">
      <label for="rpass">Mật khẩu</label>
      <input type="password" id="rpass" autocomplete="new-password">
      <label for="rpass2">Nhập lại mật khẩu</label>
      <input type="password" id="rpass2" autocomplete="new-password">
      <p class="hint">Mật khẩu từ 8 ký tự, có chữ hoa, chữ thường, số và ký tự đặc biệt.</p>
      <button id="regBtn">Đăng ký</button>
      <p class="hint" style="margin-top:16px">Đã có tài khoản? <button type="button" class="link" id="toLogin1">Đăng nhập</button></p>
    </div>
    <div id="vConf" hidden>
      <h2 style="font-size:1.5rem">Xác nhận email</h2>
      <p class="hint">Mã 6 số đã được gửi đến <b id="confMail"></b>.</p>
      <label for="code">Mã xác nhận</label>
      <input type="text" id="code" inputmode="numeric" autocomplete="one-time-code">
      <button id="confBtn">Xác nhận</button>
      <p class="hint" style="margin-top:16px"><button type="button" class="link" id="resend">Gửi lại mã</button> · <button type="button" class="link" id="toLogin2">Quay lại đăng nhập</button></p>
    </div>
    <p id="loginMsg" class="msg err" aria-live="polite"></p>
  </div>
</div>

''' + s[b:]

# 3) Thong bao dung chung mau xanh/do
rep("const msg = $('loginMsg'); msg.textContent = '';", "const msg = $('loginMsg'); setMsg('');")

# 4) Ham dang ky / xac nhan / gui lai ma
rep('async function api(path, opt = {}){', '''let pending = '';
const VIEWS = {login:'vLogin', reg:'vReg', conf:'vConf'};
function setMsg(t, ok){ const e = $('loginMsg'); e.textContent = t || ''; e.className = ok ? 'msg' : 'msg err'; }
function view(n, m, ok){ for(const k in VIEWS) $(VIEWS[k]).hidden = (k !== n); setMsg(m, ok); }
async function register(){
  const u = $('ruser').value.trim(), p = $('rpass').value;
  if(!/^\\S+@\\S+\\.\\S+$/.test(u)){ setMsg('Nhập email hợp lệ.'); return; }
  if(p !== $('rpass2').value){ setMsg('Hai mật khẩu không khớp.'); return; }
  $('regBtn').disabled = true; setMsg('');
  try{
    await cognito('SignUp', {ClientId:C.clientId, Username:u, Password:p});
    pending = u; $('confMail').textContent = u;
    view('conf', 'Đã gửi mã xác nhận, hãy kiểm tra email (cả mục Spam).', true);
  }catch(e){
    if(/UsernameExists/.test(e.message)){
      pending = u; $('confMail').textContent = u;
      view('conf', 'Email này đã đăng ký. Nếu chưa xác nhận, nhập mã hoặc bấm Gửi lại mã; nếu đã xác nhận, quay lại đăng nhập.');
    } else setMsg(/InvalidPassword/.test(e.message) ? 'Mật khẩu chưa đủ mạnh: cần 8 ký tự, có chữ hoa, chữ thường, số và ký tự đặc biệt.'
      : /NotAuthorized/.test(e.message) ? 'Hệ thống chưa mở đăng ký.' : 'Không đăng ký được, hãy thử lại.');
  }
  $('regBtn').disabled = false;
}
async function confirmReg(){
  const code = $('code').value.trim();
  if(!code){ setMsg('Nhập mã xác nhận.'); return; }
  $('confBtn').disabled = true;
  try{
    await cognito('ConfirmSignUp', {ClientId:C.clientId, Username:pending, ConfirmationCode:code});
    $('user').value = pending; $('code').value = '';
    view('login', 'Xác nhận thành công. Hãy đăng nhập.', true);
  }catch(e){
    setMsg(/CodeMismatch/.test(e.message) ? 'Mã không đúng.' : /ExpiredCode/.test(e.message) ? 'Mã đã hết hạn, bấm Gửi lại mã.' : 'Không xác nhận được, hãy thử lại.');
  }
  $('confBtn').disabled = false;
}
async function resend(){
  try{ await cognito('ResendConfirmationCode', {ClientId:C.clientId, Username:pending}); setMsg('Đã gửi lại mã, hãy kiểm tra email.', true); }
  catch{ setMsg('Không gửi lại được, hãy thử sau ít phút.'); }
}

async function api(path, opt = {}){''')

# 5) Khi hien man hinh dang nhap thi luon ve man hinh dang nhap
rep("function showLogin(){ $('app').style.display = 'none'; $('login').hidden = false; }",
    "function showLogin(){ $('app').style.display = 'none'; $('login').hidden = false; view('login'); }")

# 6) Noi cac nut
rep("$('loginBtn').onclick = login; $('logout').onclick = logout;",
    "$('loginBtn').onclick = login; $('logout').onclick = logout;\n"
    "$('toReg').onclick = () => view('reg'); $('toLogin1').onclick = $('toLogin2').onclick = () => view('login');\n"
    "$('regBtn').onclick = register; $('confBtn').onclick = confirmReg; $('resend').onclick = resend;\n"
    "$('rpass2').addEventListener('keydown', e => { if(e.key === 'Enter') register(); });\n"
    "$('code').addEventListener('keydown', e => { if(e.key === 'Enter') confirmReg(); });")

open(p, 'w', encoding='utf-8').write(s)
print('Da sua xong', p)
