// Vision IA Cliente: conecta este computador a um ou mais servidores Vision IA.
//
// A tela de monitoramento vem do próprio servidor (sempre na versão dele) e abre numa janela do
// próprio programa (WebView2, em JanelaApp.cs), com login separado por servidor. Sem o WebView2,
// abre no Edge/Chrome em "modo aplicativo".
// Este programa guarda a lista de servidores, procura servidores na rede, mostra quem está no ar,
// abre as janelas (normal ou tela cheia) e pode conectar sozinho ao entrar no Windows.
//
// Compilar: ver installer/build_client.sh (precisa das DLLs do WebView2 SDK, pacote NuGet da Microsoft)

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Vision IA Cliente")]
[assembly: AssemblyProduct("Vision IA")]
[assembly: AssemblyDescription("Conecta este computador aos servidores Vision IA")]
[assembly: AssemblyVersion("0.9.0.0")]
[assembly: AssemblyFileVersion("0.9.0.0")]

namespace VisionIA
{
    public class Server
    {
        public string Name = "";
        public string Host = "";
        public int Port = Net.DefaultPort;
        public bool Auto;
        public string Id = "";
        public int HttpsPort;          // porta HTTPS confirmada (0 = conexão sem criptografia)
        public string Pin = "";        // SHA-256 do certificado confirmado (fixado) — ver Certificado.cs
        public bool Central;           // Central Vision IA (operação de vários locais): só HTTPS, na própria porta
        // situação (não é salva)
        public bool Online;
        public string Version = "";
        public string Error = "";
        public DateTime Checked = DateTime.MinValue;
        public int OfferPort;          // o que o servidor anuncia em /api/info
        public string OfferPin = "";
        public bool PinMismatch, Declined;
        public string SeenPin = "";

        public bool Secure { get { return HttpsPort > 0 && Pin != ""; } }
        public bool IsLocal
        {
            get { var h = Host.Trim('[', ']').ToLowerInvariant(); return h == "localhost" || h == "127.0.0.1" || h == "::1"; }
        }
        string HostPart { get { return Host.Contains(":") && !Host.StartsWith("[") ? "[" + Host + "]" : Host; } }
        public string PlainUrl { get { return "http://" + HostPart + ":" + Port + "/"; } }
        public string HttpsUrl(int port) { return "https://" + HostPart + ":" + port + "/"; }
        public string Url { get { return Secure ? HttpsUrl(HttpsPort) : Central ? HttpsUrl(Port) : PlainUrl; } }
        public string InfoPath { get { return Central ? "api/central/info" : "api/info"; } }
        public string Key { get { return (Host + "_" + Port).ToLowerInvariant(); } }
        public string Title { get { return string.IsNullOrEmpty(Name) ? Host : Name; } }
    }

    public static class Store
    {
        public static readonly string Dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Vision IA Cliente");
        static readonly string ServersFile = Path.Combine(Dir, "servidores.txt");
        static readonly string OptionsFile = Path.Combine(Dir, "opcoes.txt");
        public static bool FullScreen;

        public static List<Server> Load()
        {
            var list = new List<Server>();
            try
            {
                var opts = File.Exists(OptionsFile) ? OptionsFile : Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "tela-cheia-padrao.txt");
                if (File.Exists(opts))
                    FullScreen = File.ReadAllText(opts, Encoding.UTF8).Contains("telacheia=1");
                var file = ServersFile;
                if (!File.Exists(file)) file = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "servidores-padrao.txt");
                if (!File.Exists(file)) return list;
                foreach (var raw in File.ReadAllLines(file, Encoding.UTF8))
                {
                    var line = raw.TrimStart('\uFEFF');
                    var p = line.Split('\t');
                    if (p.Length < 3 || line.StartsWith("#")) continue;
                    int port;
                    if (!int.TryParse(p[2], out port)) port = Net.DefaultPort;
                    var srv = new Server { Name = p[0], Host = p[1], Port = port, Auto = p.Length > 3 && p[3] == "1", Id = p.Length > 4 ? p[4] : "" };
                    int hp;
                    var pin = p.Length > 6 ? p[6].Trim().ToUpperInvariant() : "";
                    if (p.Length > 6 && int.TryParse(p[5], out hp) && hp > 0 && hp < 65536 && Tls.ValidPin(pin)) { srv.HttpsPort = hp; srv.Pin = pin; }
                    srv.Central = p.Length > 7 && p[7].Trim() == "central";
                    list.Add(srv);
                }
            }
            catch (Exception) { }
            return list;
        }

        public static void Save(IEnumerable<Server> servers)
        {
            Directory.CreateDirectory(Dir);
            var sb = new StringBuilder("# nome\tendereço\tporta\tabrir ao iniciar\tcódigo do servidor\tporta HTTPS\tcertificado confirmado (SHA-256)\ttipo\r\n");
            foreach (var s in servers)
                sb.Append(Clean(s.Name)).Append('\t').Append(Clean(s.Host)).Append('\t').Append(s.Port).Append('\t')
                  .Append(s.Auto ? "1" : "0").Append('\t').Append(Clean(s.Id)).Append('\t')
                  .Append(s.Secure ? s.HttpsPort.ToString() : "").Append('\t').Append(s.Secure ? s.Pin : "").Append('\t')
                  .Append(s.Central ? "central" : "servidor").Append("\r\n");
            var utf8 = new UTF8Encoding(false);
            File.WriteAllText(ServersFile, sb.ToString(), utf8);
            File.WriteAllText(OptionsFile, "telacheia=" + (FullScreen ? "1" : "0") + "\r\n", utf8);
        }

        static string Clean(string s) { return (s ?? "").Replace("\t", " ").Replace("\r", "").Replace("\n", ""); }

        // Guarda o certificado confirmado de um servidor aberto fora da lista (ao entrar no Windows, atalho)
        public static void Remember(Server s)
        {
            try
            {
                var all = Load();
                var known = all.FirstOrDefault(x => (s.Id != "" && x.Id == s.Id) || x.Key == s.Key);
                if (known == null) return;
                known.HttpsPort = s.HttpsPort;
                known.Pin = s.Pin;
                known.Central = s.Central;
                Save(all);
            }
            catch (Exception) { }
        }
    }

    public static class Net
    {
        public const int DiscoveryPort = 37020;
        // Porta do servidor: 37080 nas instalações novas (porta própria do Vision IA, desde a 1.3.2) e 8080 nas
        // anteriores. Sem resposta numa, o primeiro contato tenta a outra (ver Check).
        public const int DefaultPort = 37080;
        public const int LegacyPort = 8080;

        static int OtherDefault(int port) { return port == DefaultPort ? LegacyPort : port == LegacyPort ? DefaultPort : 0; }

        // Servidor que não respondeu numa das portas padrão: confere a outra. Só troca se quem responde é um
        // servidor Vision IA (e o mesmo, quando o código dele já é conhecido).
        static Tls.Reply TryOtherPort(Server s, Tls.Reply failed)
        {
            var we = failed.Error as WebException;
            int alt = OtherDefault(s.Port);
            if (we == null || alt == 0) return failed;
            if (we.Status != WebExceptionStatus.ConnectFailure && we.Status != WebExceptionStatus.Timeout) return failed;
            try
            {
                var probe = new Server { Host = s.Host, Port = alt };
                var r = Tls.Get(probe.PlainUrl + "api/info", null, 2000);
                if (r.Error != null) return failed;
                var id = Str(Json.Parse(r.Body), "server_id");
                if (id == "" || (s.Id != "" && s.Id != id)) return failed;
                s.Port = alt;
                return r;
            }
            catch (Exception) { return failed; }
        }
        static readonly byte[] Magic = Encoding.ASCII.GetBytes("VISIONIA-DESCOBRIR");

        // Consulta /api/info do servidor (rápido; não precisa de login). Com certificado confirmado, só por HTTPS.
        public static void Check(Server s)
        {
            s.PinMismatch = false;
            s.SeenPin = "";
            if (s.Central) { CheckCentral(s); return; }
            try
            {
                Tls.Reply r;
                if (s.Secure)
                {
                    r = Tls.Get(s.Url + "api/info", s.Pin, 3000);
                    if (r.Error != null && r.Seen != "" && r.Seen != s.Pin) { Block(s, r.Seen); return; }
                    var we = r.Error as WebException;
                    if (we != null && we.Status == WebExceptionStatus.ConnectFailure)
                    {
                        // A porta HTTPS pode ter mudado: pergunta pelo HTTP qual é. O certificado continua tendo de ser o
                        // confirmado, e a conexão nunca volta sozinha para HTTP.
                        var p = Tls.Get(s.PlainUrl + "api/info", null, 3000);
                        if (p.Error == null)
                        {
                            var pi = Json.Parse(p.Body);
                            var pin = Str(pi, "tls_sha256");
                            int np;
                            if (pin == "")
                            {
                                Fail(s, "o servidor não oferece mais HTTPS; sem criptografia a conexão fica bloqueada (fale com o administrador)");
                                return;
                            }
                            if (pin != s.Pin) { Block(s, pin); return; }
                            if (int.TryParse(Str(pi, "https_port"), out np) && np != s.HttpsPort)
                            {
                                s.HttpsPort = np;
                                r = Tls.Get(s.Url + "api/info", s.Pin, 3000);
                                if (r.Error != null && r.Seen != "" && r.Seen != s.Pin) { Block(s, r.Seen); return; }
                            }
                        }
                    }
                }
                else
                {
                    r = Tls.Get(s.PlainUrl + "api/info", null, 3000);
                    if (r.Error != null) r = TryOtherPort(s, r);
                    // Porta que não fala HTTP: pode ser uma Central (só HTTPS)
                    var fe = r.Error as WebException;
                    if (fe != null && fe.Status != WebExceptionStatus.ConnectFailure && fe.Status != WebExceptionStatus.Timeout &&
                        fe.Status != WebExceptionStatus.NameResolutionFailure && IsCentral(s)) { s.Central = true; CheckCentral(s); return; }
                }
                if (r.Error != null) throw r.Error;
                var info = Json.Parse(r.Body);
                s.Online = true;
                s.Error = "";
                s.Version = Str(info, "version");
                var id = Str(info, "server_id");
                if (id != "") s.Id = id;
                var name = Str(info, "server_name");
                if (s.Name == "" && name != "") s.Name = name;
                int hp;
                s.OfferPort = int.TryParse(Str(info, "https_port"), out hp) ? hp : 0;
                s.OfferPin = Str(info, "tls_sha256").ToUpperInvariant();
            }
            catch (WebException e)
            {
                s.Online = false;
                s.Error = e.Status == WebExceptionStatus.Timeout ? "sem resposta" :
                          e.Status == WebExceptionStatus.ConnectFailure ? "fora do ar ou porta bloqueada" :
                          e.Status == WebExceptionStatus.TrustFailure || e.Status == WebExceptionStatus.SecureChannelFailure ?
                              "falha na conexão criptografada" : "não respondeu";
            }
            catch (Exception)
            {
                s.Online = false;
                s.Error = "resposta inválida (não é um servidor Vision IA?)";
            }
            s.Checked = DateTime.Now;
        }

        // Central Vision IA: só HTTPS na porta da interface. Com o certificado confirmado, só aceita ele; no primeiro
        // contato anota o certificado apresentado (que tem de ser o anunciado) para o usuário confirmar (Tls.Offer).
        static void CheckCentral(Server s)
        {
            try
            {
                var r = Tls.Get(s.HttpsUrl(s.Port) + s.InfoPath, s.Secure ? s.Pin : null, 3000, !s.Secure);
                if (s.Secure && r.Error != null && r.Seen != "" && r.Seen != s.Pin) { Block(s, r.Seen); return; }
                if (r.Error != null) throw r.Error;
                var info = Json.Parse(r.Body);
                if (Str(info, "produto") != "central") { Fail(s, "não é uma Central Vision IA"); return; }
                var anunciado = Str(info, "tls_sha256").ToUpperInvariant();
                s.Online = true;
                s.Error = "";
                s.Version = Str(info, "versao");
                var name = Str(info, "nome");
                if (s.Name == "" && name != "") s.Name = name;
                if (!s.Secure)
                {
                    if (anunciado == "" || anunciado != r.Seen) { Fail(s, "a Central apresentou um certificado diferente do que anuncia"); return; }
                    s.OfferPort = s.Port;
                    s.OfferPin = anunciado;
                }
                s.Checked = DateTime.Now;
            }
            catch (WebException e)
            {
                Fail(s, e.Status == WebExceptionStatus.Timeout ? "sem resposta" :
                        e.Status == WebExceptionStatus.ConnectFailure ? "fora do ar ou porta bloqueada" :
                        e.Status == WebExceptionStatus.TrustFailure || e.Status == WebExceptionStatus.SecureChannelFailure ?
                            "falha na conexão criptografada" : "não respondeu");
            }
            catch (Exception) { Fail(s, "resposta inválida (não é uma Central Vision IA?)"); }
        }

        static bool IsCentral(Server s)
        {
            try
            {
                var r = Tls.Get(s.HttpsUrl(s.Port) + "api/central/info", null, 3000, true);
                return r.Error == null && Str(Json.Parse(r.Body), "produto") == "central";
            }
            catch (Exception) { return false; }
        }

        static void Block(Server s, string seen)
        {
            s.PinMismatch = true;
            s.SeenPin = seen;
            Fail(s, "certificado diferente do confirmado: conexão bloqueada");
        }

        static void Fail(Server s, string why)
        {
            s.Online = false;
            s.Error = why;
            s.Checked = DateTime.Now;
        }

        public static bool WaitOnline(Server s, int seconds)
        {
            var end = DateTime.Now.AddSeconds(seconds);
            while (true)
            {
                Check(s);
                if (s.Online || DateTime.Now > end) return s.Online;
                Thread.Sleep(3000);
            }
        }

        static string Str(Dictionary<string, string> d, string k)
        {
            string v;
            return d.TryGetValue(k, out v) && v != null ? v : "";
        }

        // Pergunta na rede quem é servidor Vision IA (difusão UDP em todas as placas de rede)
        public static List<Server> Discover(int millis)
        {
            var found = new Dictionary<string, Server>();
            using (var udp = new UdpClient(0))
            {
                udp.EnableBroadcast = true;
                foreach (var target in BroadcastAddresses())
                {
                    try { udp.Send(Magic, Magic.Length, new IPEndPoint(target, DiscoveryPort)); } catch (Exception) { }
                }
                var end = DateTime.Now.AddMilliseconds(millis);
                while (DateTime.Now < end)
                {
                    var left = (int)(end - DateTime.Now).TotalMilliseconds;
                    if (left <= 0) break;
                    udp.Client.ReceiveTimeout = left;
                    try
                    {
                        var from = new IPEndPoint(IPAddress.Any, 0);
                        var data = udp.Receive(ref from);
                        var info = Json.Parse(Encoding.UTF8.GetString(data));
                        int port;
                        if (!int.TryParse(Str(info, "port"), out port)) port = LegacyPort;
                        var s = new Server { Name = Str(info, "server_name"), Host = from.Address.ToString(), Port = port, Id = Str(info, "server_id"), Version = Str(info, "version"), Online = true };
                        int hp;
                        if (int.TryParse(Str(info, "https_port"), out hp)) { s.OfferPort = hp; s.OfferPin = Str(info, "tls_sha256").ToUpperInvariant(); }
                        found[s.Id != "" ? s.Id : s.Key] = s;
                    }
                    catch (SocketException) { break; }
                    catch (Exception) { }
                }
            }
            return found.Values.OrderBy(x => x.Title).ToList();
        }

        static List<IPAddress> BroadcastAddresses()
        {
            var list = new List<IPAddress> { IPAddress.Broadcast };
            try
            {
                foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
                {
                    if (nic.OperationalStatus != OperationalStatus.Up || nic.NetworkInterfaceType == NetworkInterfaceType.Loopback) continue;
                    foreach (var ua in nic.GetIPProperties().UnicastAddresses)
                    {
                        if (ua.Address.AddressFamily != AddressFamily.InterNetwork || ua.IPv4Mask == null) continue;
                        var ip = ua.Address.GetAddressBytes();
                        var mask = ua.IPv4Mask.GetAddressBytes();
                        var b = new byte[4];
                        for (int i = 0; i < 4; i++) b[i] = (byte)(ip[i] | ~mask[i]);
                        var addr = new IPAddress(b);
                        if (!list.Contains(addr)) list.Add(addr);
                    }
                }
            }
            catch (Exception) { }
            list.Add(IPAddress.Loopback); // servidor no próprio computador
            return list;
        }
    }

    // Leitura dos campos simples (texto e número) da resposta do servidor, sem bibliotecas extras
    public static class Json
    {
        static readonly Regex Field = new Regex("\"([A-Za-z0-9_]+)\"\\s*:\\s*(\"((?:[^\"\\\\]|\\\\.)*)\"|(-?[0-9.]+)|true|false|null)");

        public static Dictionary<string, string> Parse(string text)
        {
            var d = new Dictionary<string, string>();
            if (string.IsNullOrEmpty(text) || !text.TrimStart().StartsWith("{")) throw new FormatException("resposta não é JSON");
            foreach (Match m in Field.Matches(text))
            {
                var key = m.Groups[1].Value;
                if (d.ContainsKey(key)) continue;
                d[key] = m.Groups[3].Success ? Unescape(m.Groups[3].Value) : m.Groups[4].Success ? m.Groups[4].Value : m.Groups[2].Value;
            }
            return d;
        }

        static string Unescape(string s)
        {
            if (s.IndexOf('\\') < 0) return s;
            var sb = new StringBuilder();
            for (int i = 0; i < s.Length; i++)
            {
                var c = s[i];
                if (c != '\\' || i + 1 >= s.Length) { sb.Append(c); continue; }
                var n = s[++i];
                switch (n)
                {
                    case 'n': sb.Append('\n'); break;
                    case 'r': sb.Append('\r'); break;
                    case 't': sb.Append('\t'); break;
                    case 'b': sb.Append('\b'); break;
                    case 'f': sb.Append('\f'); break;
                    case 'u':
                        if (i + 4 < s.Length) { sb.Append((char)Convert.ToInt32(s.Substring(i + 1, 4), 16)); i += 4; }
                        break;
                    default: sb.Append(n); break;
                }
            }
            return sb.ToString();
        }
    }

    public static class Launcher
    {
        static readonly string ProfilesDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Vision IA Cliente", "perfis");

        static string FindBrowser()
        {
            var names = new[] { new[] { "Microsoft", "Edge", "msedge.exe" }, new[] { "Google", "Chrome", "chrome.exe" } };
            var bases = new[] {
                Environment.GetEnvironmentVariable("ProgramFiles(x86)"), Environment.GetEnvironmentVariable("ProgramFiles"),
                Environment.GetEnvironmentVariable("LOCALAPPDATA") };
            foreach (var n in names)
                foreach (var b in bases)
                {
                    if (string.IsNullOrEmpty(b)) continue;
                    var p = Path.Combine(b, n[0], n[1], "Application", n[2]);
                    if (File.Exists(p)) return p;
                }
            foreach (var n in names)
                foreach (var hive in new[] { Registry.LocalMachine, Registry.CurrentUser })
                {
                    try
                    {
                        using (var k = hive.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\" + n[2]))
                        {
                            var p = k == null ? null : k.GetValue(null) as string;
                            if (!string.IsNullOrEmpty(p) && File.Exists(p)) return p;
                        }
                    }
                    catch (Exception) { }
                }
            return null;
        }

        static string Safe(string s)
        {
            var sb = new StringBuilder();
            foreach (var c in s) sb.Append(char.IsLetterOrDigit(c) ? c : '_');
            return sb.ToString();
        }

        public static void Open(Server s, bool fullScreen)
        {
            var url = s.Url + "?estacao=" + Uri.EscapeDataString(Environment.MachineName);
            var browser = FindBrowser();
            if (browser == null)
            {
                Process.Start(url); // navegador padrão
                return;
            }
            // Um perfil por servidor: cada um guarda o próprio login e as próprias janelas
            var profile = Path.Combine(ProfilesDir, Safe(s.Id != "" ? s.Id : s.Key));
            Directory.CreateDirectory(profile);
            var args = new List<string> {
                "--app=\"" + url + "\"", "--user-data-dir=\"" + profile + "\"", "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required", "--window-size=1440,900" };
            if (fullScreen) args.Add("--start-fullscreen");
            Process.Start(new ProcessStartInfo(browser, string.Join(" ", args)) { UseShellExecute = false });
        }
    }

    public static class Autostart
    {
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string ValueName = "Vision IA Cliente";

        public static bool Enabled
        {
            get
            {
                try { using (var k = Registry.CurrentUser.OpenSubKey(RunKey)) return k != null && k.GetValue(ValueName) != null; }
                catch (Exception) { return false; }
            }
            set
            {
                using (var k = Registry.CurrentUser.CreateSubKey(RunKey))
                {
                    if (value) k.SetValue(ValueName, "\"" + Application.ExecutablePath + "\" --auto");
                    else if (k.GetValue(ValueName) != null) k.DeleteValue(ValueName);
                }
            }
        }
    }

    // ------------------------------------------------------------------ aparência
    public static class Theme
    {
        public static readonly Color Bg = Color.FromArgb(10, 17, 30);
        public static readonly Color Panel = Color.FromArgb(17, 27, 46);
        public static readonly Color Border = Color.FromArgb(31, 45, 70);
        public static readonly Color Text = Color.FromArgb(230, 237, 247);
        public static readonly Color Muted = Color.FromArgb(138, 151, 173);
        public static readonly Color Accent = Color.FromArgb(31, 111, 235);
        public static readonly Color Ok = Color.FromArgb(63, 185, 80);
        public static readonly Color Bad = Color.FromArgb(240, 120, 120);

        public static Button Btn(string text, bool primary = false)
        {
            var b = new Button
            {
                Text = text, AutoSize = true, FlatStyle = FlatStyle.Flat, Padding = new Padding(10, 4, 10, 4),
                BackColor = primary ? Accent : Panel, ForeColor = Text, Cursor = Cursors.Hand, Margin = new Padding(0, 0, 8, 0),
                Font = new Font("Segoe UI", 9.5f, primary ? FontStyle.Bold : FontStyle.Regular)
            };
            b.FlatAppearance.BorderColor = primary ? Accent : Border;
            return b;
        }
    }

    public class ServerDialog : Form
    {
        readonly TextBox name = new TextBox(), host = new TextBox();
        readonly NumericUpDown port = new NumericUpDown { Minimum = 1, Maximum = 65535, Value = Net.DefaultPort };
        public Server Result;

        public ServerDialog(Server s)
        {
            Text = s == null ? "Adicionar servidor" : "Editar servidor";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            StartPosition = FormStartPosition.CenterParent;
            AutoScaleMode = AutoScaleMode.Dpi;
            BackColor = Theme.Bg;
            ForeColor = Theme.Text;
            Font = new Font("Segoe UI", 9.5f);
            ClientSize = new Size(420, 250);

            var t = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16), ColumnCount = 1 };
            Func<string, Label> lbl = x => new Label { Text = x, AutoSize = true, ForeColor = Theme.Muted, Margin = new Padding(0, 6, 0, 2) };
            foreach (var c in new Control[] { name, host, port }) { c.Dock = DockStyle.Top; c.BackColor = Theme.Panel; c.ForeColor = Theme.Text; }
            t.Controls.Add(lbl("Nome (opcional, ex.: Portaria)"));
            t.Controls.Add(name);
            t.Controls.Add(lbl("Endereço IP ou nome do servidor ou da Central"));
            t.Controls.Add(host);
            t.Controls.Add(lbl("Porta"));
            t.Controls.Add(port);
            var bar = new FlowLayoutPanel { FlowDirection = FlowDirection.RightToLeft, Dock = DockStyle.Top, AutoSize = true, Margin = new Padding(0, 14, 0, 0) };
            var ok = Theme.Btn("Salvar", true);
            var cancel = Theme.Btn("Cancelar");
            bar.Controls.Add(ok);
            bar.Controls.Add(cancel);
            t.Controls.Add(bar);
            Controls.Add(t);
            AcceptButton = ok;
            CancelButton = cancel;

            if (s != null) { name.Text = s.Name; host.Text = s.Host; port.Value = Math.Max(1, Math.Min(65535, s.Port)); }
            cancel.Click += (o, e) => { DialogResult = DialogResult.Cancel; };
            ok.Click += (o, e) =>
            {
                var h = host.Text.Trim();
                var https = h.StartsWith("https://", StringComparison.OrdinalIgnoreCase);
                if (https) h = h.Substring(8);
                if (h.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) h = h.Substring(7);
                h = h.TrimEnd('/');
                var colon = h.LastIndexOf(':');
                if (colon > 0 && h.IndexOf(':') == colon)
                {
                    int p2;
                    if (int.TryParse(h.Substring(colon + 1), out p2)) { port.Value = Math.Max(1, Math.Min(65535, p2)); h = h.Substring(0, colon); }
                }
                if (h == "") { MessageBox.Show(this, "Informe o endereço do servidor.", "Vision IA Cliente"); return; }
                Result = s ?? new Server();
                Result.Name = name.Text.Trim();
                Result.Host = h;
                Result.Port = (int)port.Value;
                if (https) Result.Central = true;   // endereço https://: Central (o Cliente também descobre sozinho)
                DialogResult = DialogResult.OK;
            };
        }
    }

    public class MainForm : Form
    {
        readonly List<Server> servers;
        readonly ListView list = new ListView();
        readonly CheckBox full = new CheckBox(), auto = new CheckBox();
        readonly Label status = new Label();
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 10000 };
        bool checking, loading;

        public MainForm()
        {
            servers = Store.Load();
            Text = "Vision IA Cliente";
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
            AutoScaleMode = AutoScaleMode.Dpi;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(820, 520);
            MinimumSize = new Size(640, 420);
            BackColor = Theme.Bg;
            ForeColor = Theme.Text;
            Font = new Font("Segoe UI", 9.5f);

            var root = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(18), ColumnCount = 1, RowCount = 5 };
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));

            Control head = new Label { Text = "Vision IA Cliente", AutoSize = true, Font = new Font("Segoe UI", 16f, FontStyle.Bold), Margin = new Padding(0, 0, 0, 2) };
            // Logotipo embutido no programa (logo.png); sem ele, fica o nome em texto
            try
            {
                var res = System.Reflection.Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png");
                if (res != null)
                {
                    var img = Image.FromStream(res);
                    int h = 72, w = img.Width * h / img.Height;
                    head = new PictureBox { Image = img, SizeMode = PictureBoxSizeMode.Zoom, Size = new Size(w, h), Margin = new Padding(0, 0, 12, 4), BackColor = Color.Transparent };
                    var tag = new Label { Text = "Cliente", AutoSize = true, ForeColor = Theme.Muted, Font = new Font("Segoe UI", 11f), Margin = new Padding(0, 44, 0, 0) };
                    var top0 = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0) };
                    top0.Controls.Add(head);
                    top0.Controls.Add(tag);
                    head = top0;
                }
            }
            catch (Exception) { }
            var sub = new Label
            {
                Text = "Servidores de monitoramento deste computador. Dê dois cliques (ou Conectar) para abrir. Marque a caixa para abrir sozinho ao entrar no Windows. " +
                       "Com um servidor marcado (ou só um na lista), o atalho do Vision IA Cliente abre direto o monitoramento; esta lista fica no menu Iniciar, em Servidores do Vision IA Cliente.",
                AutoSize = true, MaximumSize = new Size(780, 0), ForeColor = Theme.Muted, Margin = new Padding(0, 0, 0, 12)
            };
            var top = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, WrapContents = true, Margin = new Padding(0) };
            top.Controls.Add(head);
            root.Controls.Add(top);
            root.Controls.Add(sub);

            list.View = View.Details;
            list.FullRowSelect = true;
            list.MultiSelect = true;
            list.CheckBoxes = true;
            list.HideSelection = false;
            list.Dock = DockStyle.Fill;
            list.BackColor = Theme.Panel;
            list.ForeColor = Theme.Text;
            list.BorderStyle = BorderStyle.FixedSingle;
            list.Columns.Add("Servidor", 210);
            list.Columns.Add("Endereço", 190);
            list.Columns.Add("Situação", 250);
            list.Columns.Add("Versão", 80);
            // Cabeçalho escuro (o padrão do Windows é branco)
            list.OwnerDraw = true;
            list.DrawColumnHeader += (o, e) =>
            {
                using (var bg = new SolidBrush(Theme.Bg)) e.Graphics.FillRectangle(bg, e.Bounds);
                using (var pen = new Pen(Theme.Border)) e.Graphics.DrawLine(pen, e.Bounds.Left, e.Bounds.Bottom - 1, e.Bounds.Right, e.Bounds.Bottom - 1);
                TextRenderer.DrawText(e.Graphics, e.Header.Text, list.Font, new Rectangle(e.Bounds.X + 6, e.Bounds.Y, e.Bounds.Width - 6, e.Bounds.Height),
                    Theme.Muted, TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.EndEllipsis);
            };
            list.DrawItem += (o, e) => { e.DrawDefault = true; };
            list.DrawSubItem += (o, e) => { e.DrawDefault = true; };
            list.DoubleClick += (o, e) => ConnectSelected();
            list.Resize += (o, e) => { if (list.Columns.Count == 4) list.Columns[3].Width = -2; };
            list.ItemChecked += (o, e) =>
            {
                if (loading) return;
                ((Server)e.Item.Tag).Auto = e.Item.Checked;
                Save();
            };
            list.KeyDown += (o, e) =>
            {
                if (e.KeyCode == Keys.Enter) ConnectSelected();
                if (e.KeyCode == Keys.Delete) RemoveSelected();
            };
            root.Controls.Add(list);

            var bar = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, WrapContents = true, Margin = new Padding(0, 12, 0, 0) };
            var bConnect = Theme.Btn("Conectar", true);
            var bAll = Theme.Btn("Abrir marcados");
            var bFind = Theme.Btn("Procurar na rede");
            var bAdd = Theme.Btn("Adicionar");
            var bEdit = Theme.Btn("Editar");
            var bDel = Theme.Btn("Remover");
            bConnect.Click += (o, e) => ConnectSelected();
            bAll.Click += (o, e) => OpenAuto(false);
            bFind.Click += (o, e) => Discover(true);
            bAdd.Click += (o, e) => AddServer();
            bEdit.Click += (o, e) => EditSelected();
            bDel.Click += (o, e) => RemoveSelected();
            foreach (var b in new[] { bConnect, bAll, bFind, bAdd, bEdit, bDel }) bar.Controls.Add(b);
            root.Controls.Add(bar);

            var opts = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, WrapContents = true, Margin = new Padding(0, 12, 0, 0) };
            full.Text = "Abrir em tela cheia (monitor de vigilância)";
            full.AutoSize = true;
            full.Checked = Store.FullScreen;
            full.CheckedChanged += (o, e) => { Store.FullScreen = full.Checked; Save(); };
            auto.Text = "Ao entrar no Windows, abrir os servidores marcados";
            auto.AutoSize = true;
            auto.Checked = Autostart.Enabled;
            auto.CheckedChanged += (o, e) =>
            {
                try { Autostart.Enabled = auto.Checked; }
                catch (Exception ex) { MessageBox.Show(this, "Não foi possível alterar: " + ex.Message, "Vision IA Cliente"); }
                if (auto.Checked && !servers.Any(s => s.Auto))
                    status.Text = "Marque a caixa ao lado dos servidores que devem abrir sozinhos.";
            };
            status.AutoSize = true;
            status.ForeColor = Theme.Muted;
            status.Margin = new Padding(0, 8, 0, 0);
            opts.Controls.Add(full);
            opts.Controls.Add(auto);
            opts.SetFlowBreak(auto, true);
            opts.Controls.Add(status);
            root.Controls.Add(opts);
            Controls.Add(root);

            Fill();
            timer.Tick += (o, e) => CheckAll();
            Shown += (o, e) =>
            {
                CheckAll();
                timer.Start();
                if (servers.Count == 0) Discover(false);
            };
        }

        void Save()
        {
            try { Store.Save(servers); }
            catch (Exception ex) { status.Text = "Não foi possível salvar: " + ex.Message; }
        }

        void Fill()
        {
            loading = true;
            var selected = new HashSet<Server>(list.SelectedItems.Cast<ListViewItem>().Select(i => (Server)i.Tag));
            list.BeginUpdate();
            list.Items.Clear();
            foreach (var s in servers)
            {
                var state = s.Checked == DateTime.MinValue ? "verificando…" : s.Online ? "● no ar" : "● " + s.Error;
                var addr = s.Host + ":" + s.Port + (s.Central ? " · Central" + (s.Secure ? " (HTTPS)" : "") : s.Secure ? " · HTTPS " + s.HttpsPort : "");
                var it = new ListViewItem(new[] { s.Title, addr, state, s.Version }) { Tag = s, Checked = s.Auto };
                it.UseItemStyleForSubItems = false;
                for (int i = 0; i < 4; i++) { it.SubItems[i].BackColor = Theme.Panel; it.SubItems[i].ForeColor = Theme.Text; }
                it.SubItems[2].ForeColor = s.Checked == DateTime.MinValue ? Theme.Muted : s.Online ? Theme.Ok : Theme.Bad;
                it.Selected = selected.Contains(s);
                list.Items.Add(it);
            }
            if (list.Items.Count > 0 && list.SelectedItems.Count == 0) list.Items[0].Selected = true;
            list.EndUpdate();
            loading = false;
            if (servers.Count == 0) status.Text = "Nenhum servidor ainda. Use \"Procurar na rede\" ou \"Adicionar\".";
        }

        void CheckAll()
        {
            if (checking || servers.Count == 0) return;
            checking = true;
            var snapshot = servers.ToList();
            ThreadPool.QueueUserWorkItem(_ =>
            {
                var threads = snapshot.Select(s => new Thread(() => { try { Net.Check(s); } catch (Exception ex) { s.Online = false; s.Error = ex.Message; } }) { IsBackground = true }).ToList();
                threads.ForEach(t => t.Start());
                threads.ForEach(t => t.Join(5000));
                try
                {
                    BeginInvoke((Action)(() => { checking = false; Save(); Fill(); }));
                }
                catch (InvalidOperationException) { }
            });
        }

        List<Server> Selected() { return list.SelectedItems.Cast<ListViewItem>().Select(i => (Server)i.Tag).ToList(); }

        void ConnectSelected()
        {
            var sel = Selected();
            if (sel.Count == 0) { status.Text = "Selecione um servidor na lista."; return; }
            foreach (var s in sel) Connect(s);
        }

        void Connect(Server s)
        {
            if (s.Checked == DateTime.MinValue || !s.Online || s.PinMismatch || (!s.Secure && s.OfferPin != ""))
            {
                Net.Check(s);
                Fill();
            }
            if (s.PinMismatch)
            {
                if (!Tls.Mismatch(this, s, Save)) { status.Text = "Conexão com " + s.Title + " bloqueada: certificado diferente do confirmado."; return; }
                Net.Check(s);
                Fill();
            }
            if (!s.Secure && s.Online)
            {
                Tls.Offer(this, s, Save);
                if (s.Secure) { Net.Check(s); Fill(); }
            }
            if (s.Central && !s.Secure)
            {
                status.Text = "A Central " + s.Title + " só abre com o certificado confirmado" + (s.Online ? "." : ": " + s.Error + ".");
                return;
            }
            if (s.Checked != DateTime.MinValue && !s.Online)
            {
                if (s.PinMismatch) { status.Text = "Conexão com " + s.Title + " bloqueada: certificado diferente do confirmado."; return; }
                if (!s.Online)
                {
                    var r = MessageBox.Show(this, s.Title + " (" + s.Host + ":" + s.Port + ") não respondeu: " + s.Error +
                        ".\n\nConfira se o computador servidor está ligado, na mesma rede, e se a porta está liberada no firewall dele.\n\nAbrir mesmo assim?",
                        "Vision IA Cliente", MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
                    if (r != DialogResult.Yes) return;
                }
            }
            try
            {
                OpenServer(s, Store.FullScreen);
                status.Text = "Abrindo " + s.Title + "…";
            }
            catch (Exception ex) { MessageBox.Show(this, "Não foi possível abrir: " + ex.Message, "Vision IA Cliente"); }
        }

        void OpenAuto(bool quiet)
        {
            var marked = servers.Where(s => s.Auto).ToList();
            if (marked.Count == 0) { if (!quiet) status.Text = "Nenhum servidor marcado. Marque a caixa ao lado do nome."; return; }
            foreach (var s in marked) Connect(s);
        }

        void AddServer()
        {
            using (var d = new ServerDialog(null))
            {
                if (d.ShowDialog(this) != DialogResult.OK) return;
                if (servers.Any(x => x.Key == d.Result.Key)) { status.Text = "Esse servidor já está na lista."; return; }
                servers.Add(d.Result);
                Save();
                Fill();
                CheckAll();
            }
        }

        void EditSelected()
        {
            var s = Selected().FirstOrDefault();
            if (s == null) { status.Text = "Selecione um servidor na lista."; return; }
            using (var d = new ServerDialog(s))
            {
                if (d.ShowDialog(this) != DialogResult.OK) return;
                s.Checked = DateTime.MinValue;
                Save();
                Fill();
                CheckAll();
            }
        }

        void RemoveSelected()
        {
            var sel = Selected();
            if (sel.Count == 0) return;
            var names = string.Join(", ", sel.Select(s => s.Title));
            if (MessageBox.Show(this, "Remover " + names + " da lista deste computador?\n\n(O servidor e as gravações não são afetados.)",
                    "Vision IA Cliente", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            servers.RemoveAll(sel.Contains);
            Save();
            Fill();
        }

        void Discover(bool manual)
        {
            status.Text = "Procurando servidores Vision IA na rede…";
            Cursor = Cursors.WaitCursor;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                List<Server> found;
                try { found = Net.Discover(2500); } catch (Exception) { found = new List<Server>(); }
                try { BeginInvoke((Action)(() => DiscoveryDone(found, manual))); } catch (InvalidOperationException) { }
            });
        }

        void DiscoveryDone(List<Server> found, bool manual)
        {
            Cursor = Cursors.Default;
            int added = 0, updated = 0;
            foreach (var f in found)
            {
                var known = servers.FirstOrDefault(s => (f.Id != "" && s.Id == f.Id) || s.Key == f.Key);
                if (known == null)
                {
                    servers.Add(f);
                    added++;
                }
                else if (known.Host != f.Host || known.Port != f.Port)
                {
                    known.Host = f.Host;  // o servidor mudou de IP: atualiza
                    known.Port = f.Port;
                    updated++;
                }
            }
            if (added > 0 || updated > 0) Save();
            Fill();
            CheckAll();
            if (found.Count == 0)
                status.Text = "Nenhum servidor respondeu. Use \"Adicionar\" e informe o IP (o servidor mostra o endereço em Configurações).";
            else
                status.Text = found.Count + " servidor(es) encontrado(s): " + added + " novo(s)" + (updated > 0 ? ", " + updated + " com endereço atualizado" : "") + ".";
            if (manual && found.Count == 0)
                MessageBox.Show(this, "Nenhum servidor Vision IA respondeu na rede.\n\nSe o servidor estiver em outra rede ou a busca for bloqueada, clique em Adicionar e informe o IP e a porta mostrados no servidor (Configurações → Servidor e estações).",
                    "Vision IA Cliente", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        // ------------------------------------------------------------------ início
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

        // Erro inesperado: registra em %APPDATA%\Vision IA Cliente\erro.log e avisa (em vez de fechar sem explicação)
        static readonly bool TestMode = Environment.GetEnvironmentVariable("VISIONIA_CLIENTE_TESTE") == "1";

        static void Fatal(object error)
        {
            try
            {
                Directory.CreateDirectory(Store.Dir);
                File.AppendAllText(Path.Combine(Store.Dir, "erro.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + error + "\r\n\r\n", new UTF8Encoding(false));
            }
            catch (Exception) { }
            if (TestMode) Environment.Exit(3);
            try
            {
                MessageBox.Show("O Vision IA Cliente encontrou um erro:\n\n" + (error is Exception ? ((Exception)error).Message : "" + error) +
                    "\n\nDetalhes em: " + Path.Combine(Store.Dir, "erro.log"), "Vision IA Cliente", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            catch (Exception) { }
        }

        [STAThread]
        static void Main(string[] args)
        {
            AppDomain.CurrentDomain.UnhandledException += (o, e) => Fatal(e.ExceptionObject);
            Application.ThreadException += (o, e) => Fatal(e.Exception);
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            try { Run(args); }
            catch (Exception ex) { Fatal(ex); }
        }

        // Abre o monitoramento: na janela do programa (WebView2) ou, sem ele, no Edge/Chrome
        public static void OpenServer(Server s, bool fullScreen)
        {
            if (AppWindow.Available) AppWindow.Open(s, fullScreen);
            else Launcher.Open(s, fullScreen);
        }

        // Fora da lista (ao entrar no Windows, testes): confere o servidor e, se ele oferecer HTTPS, pede a confirmação
        static void PrepareTls(Server s)
        {
            try
            {
                Net.Check(s);
                if (s.PinMismatch && Tls.Mismatch(null, s, () => Store.Remember(s))) Net.Check(s);
                if (!s.Secure && s.Online) Tls.Offer(null, s, () => Store.Remember(s));
            }
            catch (Exception) { }
        }

        static Server ParseServer(string hostPort, string name)
        {
            var hp = hostPort.Trim();
            var central = hp.StartsWith("https://", StringComparison.OrdinalIgnoreCase);   // https://: Central
            if (central) hp = hp.Substring(8).TrimEnd('/');
            int port = Net.DefaultPort;
            var i = hp.LastIndexOf(':');
            if (i > 0 && hp.IndexOf(':') == i && int.TryParse(hp.Substring(i + 1), out port)) hp = hp.Substring(0, i);
            else port = Net.DefaultPort;
            return new Server { Host = hp, Port = port, Name = name ?? "", Central = central };
        }

        static string Arg(string[] args, string name)
        {
            var i = Array.IndexOf(args, name);
            return i >= 0 && i + 1 < args.Length ? args[i + 1] : null;
        }

        static void Run(string[] args)
        {
            try { SetProcessDPIAware(); } catch (Exception) { }
            var vi = Array.IndexOf(args, "--verificar");
            if (vi >= 0 && vi + 1 < args.Length)
            {
                // Testes automáticos: confere os servidores salvos e a busca na rede, e grava o resultado
                var sb = new StringBuilder();
                foreach (var s in Store.Load())
                {
                    Net.Check(s);
                    sb.Append("salvo\t").Append(s.Host).Append(':').Append(s.Port).Append('\t')
                      .Append(s.Online ? "no ar" : "erro: " + s.Error).Append('\t').Append(s.Title).Append('\t').Append(s.Version).Append('\t')
                      .Append(s.Secure ? "https " + s.HttpsPort : s.OfferPin != "" ? "http (https disponível)" : "http")
                      .Append(s.PinMismatch ? " certificado-bloqueado" : "").Append(s.Central ? " central" : "").Append("\r\n");
                }
                foreach (var s in Net.Discover(2500))
                    sb.Append("encontrado\t").Append(s.Host).Append(':').Append(s.Port).Append('\t').Append(s.Title).Append('\t').Append(s.Version).Append("\r\n");
                sb.Append("janela\t").Append(AppWindow.RuntimeVersion ?? "sem WebView2").Append("\r\n");
                File.WriteAllText(args[vi + 1], sb.ToString(), new UTF8Encoding(false));
                return;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var ctx = AppContext.Current;
            Store.Load(); // lê também a opção de tela cheia
            var full = Store.FullScreen || args.Contains("--tela-cheia");

            var test = Arg(args, "--testar-janela");
            if (test != null)
            {
                RunWindowTest(ParseServer(test, "Teste"), Arg(args, "--saida") ?? "janela-teste");
                return;
            }
            var direct = Arg(args, "--abrir");
            if (direct != null)
            {
                // Atalho do computador servidor: abre direto a tela deste servidor, sem a lista
                var ds = ParseServer(direct, Arg(args, "--nome") ?? "Este computador");
                if (!ds.IsLocal) PrepareTls(ds);
                OpenServer(ds, full);
                if (ctx.Count > 0) Application.Run(ctx);
                return;
            }
            if (!args.Contains("--servidores"))
            {
                // Estação já configurada: o atalho abre direto o monitoramento, sem passar pela lista de servidores.
                // Abre os servidores marcados (cada janela espera o seu servidor ligar) ou, sem nenhum marcado,
                // o único servidor da lista. Ao entrar no Windows (--auto) valem só os marcados.
                // A lista (adicionar, editar, remover) é de quem instala: atalho "Servidores do Vision IA Cliente"
                // (--servidores) ou o botão "Servidores" da tela de espera, quando o servidor não responde.
                var saved = Store.Load();
                var toOpen = saved.Where(s => s.Auto).ToList();
                if (toOpen.Count == 0 && saved.Count == 1 && !args.Contains("--auto")) toOpen = saved;
                foreach (var s in toOpen) { PrepareTls(s); OpenServer(s, full); }
                if (ctx.Count > 0) { Application.Run(ctx); return; }
            }
            ShowServerList();
            Application.Run(ctx);
        }

        // Lista de servidores: uma só, mesmo se pedida mais de uma vez (atalho, tela de espera)
        static MainForm listForm;
        public static void ShowServerList()
        {
            if (listForm != null && !listForm.IsDisposed)
            {
                if (listForm.WindowState == FormWindowState.Minimized) listForm.WindowState = FormWindowState.Normal;
                listForm.Activate();
                return;
            }
            listForm = new MainForm();
            AppContext.Current.Track(listForm);
            listForm.Show();
        }

        // Teste automático da janela: abre o servidor, entra com o usuário de teste, fotografa a tela
        static void RunWindowTest(Server s, string output)
        {
            var log = new StringBuilder();
            Action<string> say = t => log.Append(DateTime.Now.ToString("HH:mm:ss")).Append("  ").Append(t).Append("\r\n");
            var done = false;
            Action finish = () => { done = true; File.WriteAllText(output + ".txt", log.ToString(), new UTF8Encoding(false)); Application.ExitThread(); };
            say("WebView2: " + (AppWindow.RuntimeVersion ?? "não instalado"));
            if (!AppWindow.Available) { finish(); return; }
            PrepareTls(s);   // nos testes, o certificado anunciado é aceito sozinho (endereço de rede; localhost fica em HTTP)
            say("conexao: " + (s.Secure ? "https " + s.HttpsPort + " certificado " + s.Pin.Substring(0, 16) : s.PinMismatch ? "bloqueada (certificado diferente)" : "http"));
            if (s.Central) { RunCentralTest(s, output, say, finish); return; }
            var f = new ViewerForm(s, false, null, null);
            var step = 0;
            var timeout = new System.Windows.Forms.Timer { Interval = 90000 };
            timeout.Tick += (o, e) => { say("tempo esgotado"); finish(); };
            timeout.Start();
            f.Loaded = async (v, ok) =>
            {
                if (step++ > 0) return;
                say("carregou: " + ok);
                if (!ok) { finish(); return; }
                try
                {
                    await Task.Delay(2500);
                    say("tela de login: " + await v.Run("!!document.querySelector('#login-form')"));
                    var user = System.Environment.GetEnvironmentVariable("VISIONIA_TESTE_USUARIO") ?? "admin";
                    var pass = System.Environment.GetEnvironmentVariable("VISIONIA_TESTE_SENHA") ?? "";
                    await v.Run("document.querySelector('[name=username]').value=" + Js(user) +
                                ";document.querySelector('[name=password]').value=" + Js(pass) +
                                ";document.querySelector('#login-form button').click();");
                    await Task.Delay(9000);
                    say("titulo: " + v.Text);
                    say("entrou: " + await v.Run("document.querySelector('#login').classList.contains('hidden') && !!document.querySelector('.sidebar')"));
                    say("erro de login: " + await v.Run("(document.querySelector('#login-error') || {}).textContent || ''"));
                    say("tela: " + await v.Run("location.hash + ' ' + document.querySelectorAll('.sidebar a, .sidebar button').length + ' itens no menu'"));
                    say("agente: " + await v.Run("navigator.userAgent.indexOf('VisionIA-App') >= 0"));
                    await v.CapturePng(output + ".png");
                    say("foto: " + output + ".png");
                    await TestExtraWindow(v, output, say);
                    // Botão de desligar: fecha a janela principal e a extra, e o programa termina sozinho
                    say("botao desligar: " + await v.Run("!document.querySelector('#top-off').classList.contains('hidden')"));
                    await v.Run("document.querySelector('#top-off').click()");
                    await Task.Delay(1000);
                    await v.Run("document.querySelector('dialog.dlg .primary').click()");
                    await Task.Delay(15000);
                    say("fechar programa: falhou (" + AppContext.Current.Count + " janela(s) aberta(s))");
                }
                catch (Exception ex) { say("erro: " + ex.Message); }
                finish();
            };
            AppContext.Current.Track(f);
            f.Show();
            Application.Run(AppContext.Current);
            if (done) return;
            say("fechar programa: ok");
            File.WriteAllText(output + ".txt", log.ToString(), new UTF8Encoding(false));
        }

        // Teste automático da Central (D6): entra como operador, abre o Ao vivo e confere se o vídeo de uma câmera chega
        // direto do servidor do local (certificado dele aceito só por ter sido informado pela Central)
        static void RunCentralTest(Server s, string output, Action<string> say, Action finish)
        {
            say("conexao: " + (s.Secure ? "central https " + s.Port + " certificado " + s.Pin.Substring(0, 16) : "central sem certificado confirmado: " + s.Error));
            if (!s.Secure) { finish(); return; }
            var f = new ViewerForm(s, false, null, null);
            var step = 0;
            var timeout = new System.Windows.Forms.Timer { Interval = 120000 };
            timeout.Tick += (o, e) => { say("tempo esgotado"); finish(); };
            timeout.Start();
            f.Loaded = async (v, ok) =>
            {
                if (step++ > 0) return;
                say("carregou: " + ok);
                if (!ok) { finish(); return; }
                try
                {
                    await Task.Delay(2500);
                    var user = System.Environment.GetEnvironmentVariable("VISIONIA_TESTE_USUARIO") ?? "";
                    var pass = System.Environment.GetEnvironmentVariable("VISIONIA_TESTE_SENHA") ?? "";
                    await v.Run("document.querySelector('#login-form [name=usuario]').value=" + Js(user) +
                                ";document.querySelector('#login-form [name=senha]').value=" + Js(pass) +
                                ";document.querySelector('#login-form button').click();");
                    // D7: verificação em duas etapas (o código vem do "celular" da CI)
                    var pediu = "false";
                    for (var i = 0; i < 10 && pediu != "true"; i++)
                    {
                        await Task.Delay(500);
                        pediu = await v.Run("!document.querySelector('#login-codigo').classList.contains('hidden')");
                    }
                    say("pediu o codigo: " + pediu);
                    if (pediu == "true")
                        await v.Run("document.querySelector('#login-form [name=codigo]').value=" +
                                    Js(System.Environment.GetEnvironmentVariable("VISIONIA_TESTE_CODIGO") ?? "") +
                                    ";document.querySelector('#login-form button').click();");
                    await Task.Delay(6000);
                    say("entrou: " + await v.Run("!document.querySelector('#shell').classList.contains('hidden')"));
                    say("menu: " + await v.Run("[...document.querySelectorAll('#sidenav .nav-item')].map(x => x.textContent).join(', ')"));
                    await v.Run("document.querySelector('.op-cam') && document.querySelector('.op-cam').click()");
                    var video = "false";
                    for (var i = 0; i < 30 && video != "true"; i++)
                    {
                        await Task.Delay(1000);
                        video = await v.Run("!!document.querySelector('.op-quadro img[src]')");
                    }
                    say("video: " + video);
                    say("quadro: " + await v.Run("[...document.querySelectorAll('.op-quadro')].map(x => x.innerText.replace(/\\n/g, ' / ')).join(' | ')"));
                    await v.CapturePng(output + ".png");
                    say("foto: " + output + ".png");
                }
                catch (Exception ex) { say("erro: " + ex.Message); }
                finish();
            };
            f.Show();
            Application.Run(AppContext.Current);
        }

        // Multitelas: o botão "Nova janela" do Monitoramento abre outra janela do programa, já logada, com o mosaico
        static async Task TestExtraWindow(ViewerForm v, string output, Action<string> say)
        {
            await v.Run("location.hash='#/visualizacao'");
            await Task.Delay(4000);
            say("botao nova janela: " + await v.Run("!!document.querySelector('#new-win')"));
            await v.Run("document.querySelector('#new-win') && document.querySelector('#new-win').click()");
            ViewerForm extra = null;
            for (var i = 0; i < 40 && extra == null; i++)
            {
                await Task.Delay(500);
                extra = AppContext.Current.Viewers.FirstOrDefault(x => !x.IsMain);
            }
            if (extra == null) { say("nova janela: nao abriu"); return; }
            for (var i = 0; i < 40 && extra.Web.CoreWebView2 == null; i++) await Task.Delay(500);
            if (extra.Web.CoreWebView2 == null) { say("nova janela: sem conteudo"); return; }
            await Task.Delay(8000);
            say("nova janela endereco: " + await extra.Run("location.href"));
            say("nova janela titulo: " + extra.Text);
            say("nova janela largura do mosaico: " + await extra.Run("Math.round(100 * (document.querySelector('#vgrid') || {getBoundingClientRect: () => ({width: 0})}).getBoundingClientRect().width / window.innerWidth) + '%'"));
            say("nova janela interface simples: " + await extra.Run("document.body.classList.contains('ui-simples')"));
            // mosaico ocupando a maior parte da largura (a interface simples espremia tudo numa coluna de 104 px)
            var ok = await extra.Run("!!document.querySelector('#bar') && document.querySelector('#login').classList.contains('hidden') && document.body.classList.contains('extra-window') && !document.querySelector('#new-win') && document.querySelector('#vgrid').getBoundingClientRect().width > window.innerWidth * 0.5");
            say("nova janela texto: " + await extra.Run("(document.body.innerText || '').replace(/\\s+/g, ' ').slice(0, 240)"));
            say("nova janela: " + (ok == "true" ? "ok" : "falhou (" + ok + ")"));
            try { await extra.CapturePng(output + "-janela2.png"); } catch (Exception ex) { say("foto da nova janela: " + ex.Message); }
        }

        static string Js(string s)
        {
            return "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\n", "\\n") + "\"";
        }
    }
}
