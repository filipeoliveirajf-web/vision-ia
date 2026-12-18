// Conexão criptografada (HTTPS) com o servidor e fixação do certificado.
//
// O servidor anuncia em /api/info a porta HTTPS e a impressão digital (SHA-256) do certificado dele. Na primeira
// conexão o Cliente confere se o certificado apresentado é o anunciado e mostra a impressão digital para o usuário
// conferir com a do painel do servidor (Manutenção → Rede). Confirmada, ela fica guardada (fixada) e o Cliente só
// aceita esse certificado daí em diante: outro computador se passando pelo servidor é bloqueado, e o Cliente nunca
// volta sozinho para HTTP sem criptografia.
// O próprio computador do servidor (localhost) continua em HTTP: não há rede no meio.

using System;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

namespace VisionIA
{
    public static class Tls
    {
        public static readonly bool TestMode = Environment.GetEnvironmentVariable("VISIONIA_CLIENTE_TESTE") == "1";

        static Tls()
        {
            try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch (Exception) { }
        }

        public class Reply
        {
            public string Body = "";
            public string Seen = "";      // impressão digital do certificado que o servidor apresentou
            public Exception Error;
        }

        public static string Sha256(byte[] der)
        {
            using (var h = SHA256.Create()) return BitConverter.ToString(h.ComputeHash(der)).Replace("-", "");
        }

        public static bool ValidPin(string pin)
        {
            if (pin == null || pin.Length != 64) return false;
            foreach (var c in pin) if (!Uri.IsHexDigit(c)) return false;
            return true;
        }

        public static string Pretty(string fp)
        {
            if (string.IsNullOrEmpty(fp)) return "";
            var sb = new StringBuilder();
            for (int i = 0; i < fp.Length; i += 2)
            {
                if (i > 0) sb.Append(i % 32 == 0 ? "\n" : ":");
                sb.Append(fp, i, Math.Min(2, fp.Length - i));
            }
            return sb.ToString();
        }

        // Impressão digital do primeiro certificado de um texto PEM (o que o WebView2 entrega)
        public static string FromPem(string pem)
        {
            const string begin = "-----BEGIN CERTIFICATE-----", end = "-----END CERTIFICATE-----";
            var i = pem.IndexOf(begin, StringComparison.Ordinal);
            var j = i < 0 ? -1 : pem.IndexOf(end, i, StringComparison.Ordinal);
            if (i < 0 || j < 0) return "";
            var b64 = pem.Substring(i + begin.Length, j - i - begin.Length).Replace("\r", "").Replace("\n", "").Trim();
            return Sha256(Convert.FromBase64String(b64));
        }

        // GET simples. Em HTTPS só aceita o certificado com a impressão digital "pin" (nunca "qualquer um").
        // firstContact: primeiro contato com uma Central (só HTTPS): lê a resposta para comparar a impressão digital
        // anunciada com a apresentada; nada é aceito sem o usuário confirmar (Offer).
        public static Reply Get(string url, string pin, int timeout, bool firstContact = false)
        {
            var r = new Reply();
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Timeout = timeout;
                req.ReadWriteTimeout = timeout;
                req.Proxy = null;
                req.KeepAlive = false;  // cada verificação confere o certificado de novo
                if (url.StartsWith("https:", StringComparison.OrdinalIgnoreCase))
                    req.ServerCertificateValidationCallback = (o, cert, chain, errors) =>
                    {
                        r.Seen = cert == null ? "" : Sha256(cert.GetRawCertData());
                        return firstContact || (pin != null && r.Seen == pin);
                    };
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    r.Body = sr.ReadToEnd();
            }
            catch (Exception e) { r.Error = e; }
            return r;
        }

        // Primeira conexão com um servidor que oferece HTTPS: confere e pede confirmação da impressão digital
        public static void Offer(IWin32Window owner, Server s, Action save)
        {
            if (s.Secure || (s.IsLocal && !s.Central) || s.Declined || s.OfferPort <= 0 || !ValidPin(s.OfferPin)) return;
            var r = Get(s.HttpsUrl(s.OfferPort) + s.InfoPath, s.OfferPin, 4000);
            if (r.Error != null)
            {
                if (r.Seen != "" && r.Seen != s.OfferPin && !TestMode)
                    MessageBox.Show(owner, (s.Central ? "A Central " : "O servidor ") + s.Title + " anunciou um certificado, mas a porta HTTPS apresentou outro.\n\n" +
                        "Por segurança, a conexão criptografada não foi ativada. Avise o administrador.",
                        "Vision IA Cliente", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            var ok = TestMode || MessageBox.Show(owner, (s.Central
                ? "A Central " + s.Title + " (" + s.Host + ") reúne as câmeras de vários locais e só abre com conexão criptografada.\n\n" +
                  "Impressão digital do certificado (SHA-256):\n\n" + Pretty(s.OfferPin) + "\n\n" +
                  "Confira se é a mesma mostrada pelo administrador da Central (página Configurações). Confirmando, este computador " +
                  "passa a aceitar só este certificado. Os servidores dos locais são confirmados pela própria Central.\n\nConfiar neste certificado?"
                : "O servidor " + s.Title + " (" + s.Host + ") oferece conexão criptografada (HTTPS).\n\n" +
                  "Impressão digital do certificado (SHA-256):\n\n" + Pretty(s.OfferPin) + "\n\n" +
                  "Confira se é a mesma mostrada no servidor, em Manutenção → Rede. Confirmando, este computador passa a " +
                  "aceitar só este certificado (outro computador se passando pelo servidor é bloqueado).\n\nConfiar neste certificado?"),
                "Vision IA Cliente — conexão criptografada", MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.Yes;
            if (!ok) { s.Declined = true; return; }
            s.Pin = s.OfferPin;
            s.HttpsPort = s.OfferPort;
            if (save != null) save();
        }

        // O certificado mudou: bloqueia; só segue se o usuário confirmar o novo (nunca sozinho, nem nos testes)
        public static bool Mismatch(IWin32Window owner, Server s, Action save)
        {
            if (!s.PinMismatch) return true;
            if (TestMode || !ValidPin(s.SeenPin)) return false;
            var r = MessageBox.Show(owner,
                "ATENÇÃO: o certificado do servidor " + s.Title + " (" + s.Host + ") não é o que este computador confirmou antes.\n\n" +
                "Confirmado:\n" + Pretty(s.Pin) + "\n\nApresentado agora:\n" + Pretty(s.SeenPin) + "\n\n" +
                "Isso acontece quando o servidor é reinstalado sem restaurar o backup, ou quando outro computador tenta se passar " +
                "por ele. A conexão foi bloqueada.\n\nSó confie no novo certificado se o administrador confirmar a nova impressão " +
                "digital (Manutenção → Rede, no servidor). Confiar no novo certificado?",
                "Vision IA Cliente — certificado diferente", MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2);
            if (r != DialogResult.Yes) return false;
            s.Pin = s.SeenPin;
            s.PinMismatch = false;
            if (save != null) save();
            return true;
        }
    }
}
