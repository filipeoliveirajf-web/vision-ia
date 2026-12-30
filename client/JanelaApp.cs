// Janela própria do Vision IA: a tela de monitoramento roda dentro do programa (componente WebView2,
// que já vem no Windows 10 e 11), sem abrir navegador, barra de endereço ou abas.
//
// - uma janela por servidor, com login e dados guardados separados para cada um;
// - "Nova janela" (multitelas) abre outra janela do programa, no monitor escolhido;
// - tela cheia pelo botão da própria tela ou F11;
// - se o servidor cair ou ainda estiver ligando, mostra um aviso e reconecta sozinho;
// - com HTTPS, só aceita o certificado confirmado para o servidor (Certificado.cs); outro certificado é bloqueado.
// Sem o WebView2 (Windows muito antigo), o Cliente volta a abrir no Edge/Chrome em modo aplicativo.

using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace VisionIA
{
    // Mantém o programa aberto enquanto houver alguma janela (lista de servidores ou monitoramento)
    public class AppContext : ApplicationContext
    {
        public static readonly AppContext Current = new AppContext();
        readonly List<Form> forms = new List<Form>();

        public void Track(Form f)
        {
            forms.Add(f);
            f.FormClosed += (o, e) =>
            {
                forms.Remove(f);
                if (forms.Count == 0) ExitThread();
            };
        }

        public int Count { get { return forms.Count; } }

        // Botão de desligar da tela: fecha todas as janelas (monitoramento, janelas extras, lista de servidores)
        public void CloseAll() { foreach (var f in forms.ToArray()) f.Close(); }
        public IEnumerable<ViewerForm> Viewers { get { return forms.OfType<ViewerForm>(); } }
    }

    public static class AppWindow
    {
        static readonly string DataDir = Path.Combine(
            System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData), "Vision IA Cliente", "programa");
        static readonly Dictionary<string, Task<CoreWebView2Environment>> envs = new Dictionary<string, Task<CoreWebView2Environment>>();
        static string version;

        // Versão do WebView2 instalada no Windows (null = não instalado)
        public static string RuntimeVersion
        {
            get
            {
                if (version != null) return version == "" ? null : version;
                try { version = CoreWebView2Environment.GetAvailableBrowserVersionString() ?? ""; }
                catch (Exception) { version = ""; }
                return version == "" ? null : version;
            }
        }

        public static bool Available { get { return RuntimeVersion != null; } }

        static string Safe(string s)
        {
            var sb = new StringBuilder();
            foreach (var c in s) sb.Append(char.IsLetterOrDigit(c) ? c : '_');
            return sb.ToString();
        }

        // Um ambiente por servidor (cada um guarda o próprio login), reaproveitado pelas janelas extras
        public static Task<CoreWebView2Environment> Env(Server s)
        {
            var folder = Path.Combine(DataDir, Safe(s.Id != "" ? s.Id : s.Key));
            Task<CoreWebView2Environment> t;
            if (!envs.TryGetValue(folder, out t))
            {
                Directory.CreateDirectory(folder);
                var opts = new CoreWebView2EnvironmentOptions("--autoplay-policy=no-user-gesture-required --disable-features=Translate");
                t = CoreWebView2Environment.CreateAsync(null, folder, opts);
                envs[folder] = t;
            }
            return t;
        }

        // Certificados dos servidores dos locais que a Central (certificado fixado) informou à tela dela:
        // Central → (endereço https "host:porta" → impressão digital SHA-256). Valem enquanto o programa está aberto.
        static readonly Dictionary<string, Dictionary<string, string>> vouched = new Dictionary<string, Dictionary<string, string>>();

        public static void Vouch(Server central, string authority, string pin)
        {
            lock (vouched)
            {
                Dictionary<string, string> d;
                if (!vouched.TryGetValue(central.Key, out d)) vouched[central.Key] = d = new Dictionary<string, string>();
                d[authority.ToLowerInvariant()] = pin;
            }
        }

        public static bool Vouched(Server central, string authority, string pin)
        {
            lock (vouched)
            {
                Dictionary<string, string> d;
                string known;
                return central.Central && central.Secure && vouched.TryGetValue(central.Key, out d) &&
                       d.TryGetValue(authority.ToLowerInvariant(), out known) && known == pin;
            }
        }

        // Abre (ou traz para a frente) a janela de monitoramento do servidor
        public static void Open(Server s, bool fullScreen)
        {
            var open = AppContext.Current.Viewers.FirstOrDefault(v => v.Server.Key == s.Key && v.IsMain);
            if (open != null)
            {
                if (open.WindowState == FormWindowState.Minimized) open.WindowState = FormWindowState.Maximized;
                open.Activate();
                return;
            }
            var f = new ViewerForm(s, fullScreen, null, null);
            AppContext.Current.Track(f);
            f.Show();
        }
    }

    public class ViewerForm : Form
    {
        public readonly Server Server;
        public bool IsMain { get { return newWindow == null; } }
        readonly WebView2 web = new WebView2();
        readonly Label wait = new Label();
        readonly Button servers = Theme.Btn("Servidores…");
        readonly Timer retry = new Timer { Interval = 4000 };
        readonly bool startFull;
        CoreWebView2NewWindowRequestedEventArgs newWindow;
        CoreWebView2Deferral deferral;
        bool full, offline, ready;
        string certBlocked;
        FormBorderStyle oldBorder;
        FormWindowState oldState;
        Rectangle oldBounds;

        // Testes automáticos: chamado quando a página termina de carregar
        public Action<ViewerForm, bool> Loaded;

        public WebView2 Web { get { return web; } }

        public ViewerForm(Server s, bool fullScreen, CoreWebView2NewWindowRequestedEventArgs request, CoreWebView2Deferral def)
        {
            Server = s;
            startFull = fullScreen;
            newWindow = request;
            deferral = def;
            Text = s.Title + " · Vision IA";
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
            BackColor = Theme.Bg;
            ForeColor = Theme.Text;
            Font = new Font("Segoe UI", 10f);
            MinimumSize = new Size(800, 500);
            if (request != null && request.WindowFeatures != null && request.WindowFeatures.HasPosition)
            {
                // Janela extra (multitelas): no lugar pedido pela tela (normalmente outro monitor)
                var wf = request.WindowFeatures;
                StartPosition = FormStartPosition.Manual;
                Location = new Point((int)wf.Left, (int)wf.Top);
                Size = wf.HasSize ? SizeFromClientSize(new Size((int)Math.Max(800, wf.Width), (int)Math.Max(500, wf.Height))) : new Size(1280, 760);
            }
            else
            {
                StartPosition = FormStartPosition.CenterScreen;
                Size = new Size(1440, 900);
                if (request == null) WindowState = FormWindowState.Maximized;
            }

            wait.Dock = DockStyle.Fill;
            wait.TextAlign = ContentAlignment.MiddleCenter;
            wait.ForeColor = Theme.Muted;
            wait.Font = new Font("Segoe UI", 13f);
            wait.Text = "Abrindo " + s.Title + "…";
            // Servidor fora do ar ou bloqueado: a lista de servidores fica a um clique, na própria tela de espera
            servers.Visible = false;
            servers.Margin = new Padding(0);
            servers.Click += (o, e) => MainForm.ShowServerList();
            wait.Controls.Add(servers);
            wait.Resize += (o, e) => servers.Location = new Point(Math.Max(0, wait.ClientSize.Width - servers.Width - 24), Math.Max(0, wait.ClientSize.Height - servers.Height - 24));
            web.Dock = DockStyle.Fill;
            web.DefaultBackgroundColor = Theme.Bg;
            web.Visible = false;
            Controls.Add(web);
            Controls.Add(wait);

            retry.Tick += (o, e) => TryReconnect();
            Shown += async (o, e) => await Init();
            FormClosed += (o, e) => { retry.Stop(); };
        }

        async Task Init()
        {
            try
            {
                var env = await AppWindow.Env(Server);
                await web.EnsureCoreWebView2Async(env);
            }
            catch (Exception ex)
            {
                if (deferral != null) { deferral.Complete(); deferral = null; }
                wait.Text = "Não foi possível abrir a janela do Vision IA:\n" + ex.Message;
                servers.Visible = IsMain;
                if (Loaded != null) Loaded(this, false);
                return;
            }
            var core = web.CoreWebView2;
            var st = core.Settings;
            st.UserAgent = st.UserAgent + " VisionIA-App/" + Application.ProductVersion;
            st.IsStatusBarEnabled = false;
            st.AreDefaultContextMenusEnabled = false;
            st.AreDevToolsEnabled = System.Environment.GetEnvironmentVariable("VISIONIA_DEVTOOLS") == "1";
            st.IsGeneralAutofillEnabled = false;
            st.IsPasswordAutosaveEnabled = false;
            st.AreBrowserAcceleratorKeysEnabled = st.AreDevToolsEnabled;  // sem Ctrl+P, Ctrl+F, F5 de navegador
            st.IsZoomControlEnabled = true;

            core.DocumentTitleChanged += (o, e) =>
            {
                var t = core.DocumentTitle;
                if (!string.IsNullOrEmpty(t) && !t.StartsWith("http")) Text = t;
            };
            core.ContainsFullScreenElementChanged += (o, e) => SetFull(core.ContainsFullScreenElement || (startFull && IsMain));
            core.WindowCloseRequested += (o, e) => Close();
            core.NewWindowRequested += OnNewWindow;
            core.PermissionRequested += (o, e) =>
            {
                // Avisos na área de trabalho, escolha de monitor (multitelas) e área de transferência
                if (e.PermissionKind == CoreWebView2PermissionKind.Notifications ||
                    e.PermissionKind == CoreWebView2PermissionKind.WindowManagement ||
                    e.PermissionKind == CoreWebView2PermissionKind.ClipboardRead)
                    e.State = CoreWebView2PermissionState.Allow;
            };
            core.WebMessageReceived += (o, e) =>
            {
                string msg = null;
                try { msg = e.TryGetWebMessageAsString(); } catch (Exception) { }
                if (msg == "tela-cheia") SetFull(!full);
                // Depois deste evento: fechar a janela de dentro do aviso da própria página derruba o WebView2
                else if (msg == "fechar-programa" && FromServer(e.Source)) BeginInvoke(new Action(AppContext.Current.CloseAll));
                else if (msg != null && msg.StartsWith("certificados\n", StringComparison.Ordinal)) Certificates(msg, e.Source);
            };
            core.NavigationCompleted += (o, e) =>
            {
                if (e.IsSuccess)
                {
                    offline = false;
                    retry.Stop();
                    ShowWeb();
                    if (Loaded != null) Loaded(this, true);
                }
                else if (certBlocked != null) Block(certBlocked);
                else if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                {
                    GoOffline("Sem conexão com o servidor " + Server.Title + " (" + Server.Host + ":" + Server.Port + ").");
                }
            };
            core.ProcessFailed += (o, e) => GoOffline("A tela do Vision IA parou de responder. Reabrindo…");
            // Certificado autoassinado do servidor: aceito só se for o confirmado (fixado) para este servidor
            core.ServerCertificateErrorDetected += (o, e) =>
            {
                string fp = "";
                try { fp = Tls.FromPem(e.ServerCertificate.ToPemEncoding()); } catch (Exception) { }
                if (Server.Secure && fp != "" && fp == Server.Pin)
                {
                    e.Action = CoreWebView2ServerCertificateErrorAction.AlwaysAllow;
                    return;
                }
                // Tela da Central: vídeo e fotos vêm direto do servidor do local, com o certificado que a Central informou
                Uri req;
                if (Server.Central && Uri.TryCreate(e.RequestUri, UriKind.Absolute, out req) && req.Scheme == "https" &&
                    fp != "" && AppWindow.Vouched(Server, req.Authority, fp))
                {
                    e.Action = CoreWebView2ServerCertificateErrorAction.AlwaysAllow;
                    return;
                }
                e.Action = CoreWebView2ServerCertificateErrorAction.Cancel;
                Uri own;
                if (Server.Central && Uri.TryCreate(e.RequestUri, UriKind.Absolute, out req) && Uri.TryCreate(Server.Url, UriKind.Absolute, out own) &&
                    !string.Equals(req.Authority, own.Authority, StringComparison.OrdinalIgnoreCase))
                    return;   // servidor de um local sem certificado confirmado pela Central: só aquele vídeo fica de fora
                certBlocked = Server.Secure
                    ? "O certificado apresentado pelo servidor " + Server.Title + " não é o confirmado neste computador.\nConexão bloqueada por segurança."
                    : "O servidor " + Server.Title + " exige conexão criptografada (HTTPS), mas o certificado dele ainda não foi confirmado neste computador.";
            };
            // F11: tela cheia da janela (o próprio WebView2 não repassa a tecla para o programa)
            await core.AddScriptToExecuteOnDocumentCreatedAsync(
                "window.addEventListener('keydown',function(e){if(e.key==='F11'){e.preventDefault();" +
                "window.chrome.webview.postMessage('tela-cheia');}},true);");

            if (newWindow != null)
            {
                newWindow.NewWindow = core;
                newWindow.Handled = true;
                deferral.Complete();
                deferral = null;
                ShowWeb();
                return;
            }
            if (startFull) SetFull(true);
            if (Server.PinMismatch)
            {
                Block("O certificado apresentado pelo servidor " + Server.Title + " não é o confirmado neste computador.\nConexão bloqueada por segurança.");
                if (Loaded != null) Loaded(this, false);
                return;
            }
            Navigate();
        }

        // A mensagem veio de uma página deste servidor (e não de outro endereço)?
        bool FromServer(string source)
        {
            Uri src, own;
            return Uri.TryCreate(source ?? "", UriKind.Absolute, out src) && Uri.TryCreate(Server.Url, UriKind.Absolute, out own) &&
                   src.Scheme == own.Scheme && string.Equals(src.Authority, own.Authority, StringComparison.OrdinalIgnoreCase);
        }

        // A tela da Central informa os servidores dos locais ("certificados\nhttps://host:porta SHA256\n..."). Só vale
        // vindo da própria Central (certificado fixado); responde para a tela abrir o vídeo depois de registrado.
        void Certificates(string msg, string source)
        {
            Uri src, own;
            if (!Server.Central || !Server.Secure || !Uri.TryCreate(source ?? "", UriKind.Absolute, out src) ||
                !Uri.TryCreate(Server.Url, UriKind.Absolute, out own) || src.Scheme != "https" ||
                !string.Equals(src.Authority, own.Authority, StringComparison.OrdinalIgnoreCase)) return;
            foreach (var line in msg.Split('\n').Skip(1))
            {
                var p = line.Trim().Split(' ');
                Uri u;
                if (p.Length != 2 || !Uri.TryCreate(p[0], UriKind.Absolute, out u) || u.Scheme != "https") continue;
                var pin = p[1].ToUpperInvariant();
                if (Tls.ValidPin(pin)) AppWindow.Vouch(Server, u.Authority, pin);
            }
            try { web.CoreWebView2.PostWebMessageAsString("certificados-ok"); } catch (Exception) { }
        }

        // Bloqueio por certificado: não tenta de novo sozinho (seria repetir a conexão com quem não é o servidor)
        void Block(string why)
        {
            if (!IsMain) return;
            retry.Stop();
            offline = false;
            wait.Text = why + "\n\nFeche esta janela e conecte pela lista de servidores do Vision IA Cliente (botão Servidores) para conferir o certificado " +
                        "com o administrador (Manutenção → Rede, no servidor).";
            wait.ForeColor = Theme.Bad;
            servers.Visible = true;
            wait.Visible = true;
            web.Visible = false;
        }

        string StartUrl { get { return Server.Url + "?estacao=" + Uri.EscapeDataString(System.Environment.MachineName); } }

        void Navigate()
        {
            ready = true;
            try { web.CoreWebView2.Navigate(StartUrl); }
            catch (Exception ex) { GoOffline(ex.Message); }
        }

        void ShowWeb()
        {
            web.Visible = true;
            wait.Visible = false;
        }

        void GoOffline(string why)
        {
            if (!IsMain) return; // janelas extras: a principal cuida de reconectar
            offline = true;
            wait.Text = why + "\n\nTentando de novo sozinho. Confira se o computador servidor está ligado e na rede.";
            servers.Visible = true;
            wait.Visible = true;
            web.Visible = false;
            retry.Start();
        }

        void TryReconnect()
        {
            if (!offline || !ready) return;
            retry.Stop();
            var s = Server;
            Task.Run(() => { try { Net.Check(s); } catch (Exception) { } }).ContinueWith(t =>
            {
                if (IsDisposed) return;
                if (s.PinMismatch) Block("O certificado apresentado pelo servidor " + s.Title + " não é o confirmado neste computador.\nConexão bloqueada por segurança.");
                else if (s.Online) { wait.Text = "Reconectando…"; Navigate(); }
                else retry.Start();
            }, TaskScheduler.FromCurrentSynchronizationContext());
        }

        void OnNewWindow(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            // Só abre como janela do programa o que é do próprio servidor (multitelas); o resto vai para o navegador
            Uri u;
            if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out u) || !e.Uri.StartsWith(Server.Url, StringComparison.OrdinalIgnoreCase))
            {
                e.Handled = true;
                try { System.Diagnostics.Process.Start(e.Uri); } catch (Exception) { }
                return;
            }
            var def = e.GetDeferral();
            var f = new ViewerForm(Server, false, e, def);
            AppContext.Current.Track(f);
            f.Show();
        }

        void SetFull(bool on)
        {
            if (on == full) return;
            full = on;
            if (on)
            {
                oldBorder = FormBorderStyle;
                oldState = WindowState;
                oldBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                var screen = Screen.FromControl(this).Bounds;
                FormBorderStyle = FormBorderStyle.None;
                WindowState = FormWindowState.Normal;
                Bounds = screen;
                TopMost = false;
            }
            else
            {
                FormBorderStyle = oldBorder == FormBorderStyle.None ? FormBorderStyle.Sizable : oldBorder;
                Bounds = oldBounds;
                WindowState = oldState;
            }
        }

        // Testes automáticos: roda um script na página e devolve o resultado (JSON)
        public Task<string> Run(string script) { return web.CoreWebView2.ExecuteScriptAsync(script); }

        public async Task CapturePng(string pngPath)
        {
            using (var fs = File.Create(pngPath))
                await web.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, fs);
        }
    }
}
