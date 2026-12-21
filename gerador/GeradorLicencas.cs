// Vision IA - Gerador de Licenças (uso exclusivo do fornecedor).
//
// Programa Windows (.NET Framework 4.8, já presente no Windows 10/11): gera os arquivos .vlic
// assinados com a chave privada Ed25519 do fornecedor, sem Python nem outros programas.
// O conteúdo assinado é idêntico ao do scripts/licencas.py (JSON com chaves em ordem, sem espaços).
//
// Também funciona por linha de comando (usado nos testes):
//   VisionIA-Gerador-de-Licencas.exe --emitir --chave chave_privada.pem --instalacao VIA-XXXX-XXXX-XXXX
//     --cliente "Nome" [--documento X] --plano completo|core|seguranca|varejo|estacionamento [--modulos CORE,LPR]
//     --cameras 64 [--cameras-ia 0] [--usuarios 20] [--empresas 1] --vencimento 2027-12-31 [--obs X]
//     [--saida arquivo.vlic] [--chave-publica chave_publica.pem]
//     [--face-recursos DETECTION,VERIFICATION,...] [--face-cameras 32] [--face-cadastros 5000]
//     (Vision Face: sem --face-recursos, todos os recursos; 0 = sem limite)
//   Licença de central (Central de Infraestrutura, divide o total entre os servidores):
//     --central VIC1-... (no lugar de --instalacao) [--servidores 0] [--tolerancia 30]
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

[assembly: AssemblyTitle("Vision IA - Gerador de Licenças")]
[assembly: AssemblyProduct("Vision IA")]
[assembly: AssemblyDescription("Gera licenças do Vision IA (uso do fornecedor)")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace VisionIALicencas
{
    // ------------------------------------------------------------------ Ed25519 (RFC 8032)
    public static class Ed25519
    {
        static readonly BigInteger P = BigInteger.Pow(2, 255) - 19;
        static readonly BigInteger L = BigInteger.Pow(2, 252) + BigInteger.Parse("27742317777372353535851937790883648493");
        static readonly BigInteger D = Mod(-121665 * Inv(121666));
        static readonly BigInteger SqrtM1 = BigInteger.ModPow(2, (P - 1) / 4, P);
        static readonly BigInteger[] G = MakeBase();

        static BigInteger Mod(BigInteger a) { var r = a % P; return r.Sign < 0 ? r + P : r; }
        static BigInteger ModL(BigInteger a) { var r = a % L; return r.Sign < 0 ? r + L : r; }
        static BigInteger Inv(BigInteger a) { return BigInteger.ModPow(Mod(a), P - 2, P); }

        static BigInteger RecoverX(BigInteger y, int sign)
        {
            var x2 = Mod((y * y - 1) * Inv(D * y * y + 1));
            if (x2.IsZero) { if (sign != 0) throw new ArgumentException("ponto inválido"); return 0; }
            var x = BigInteger.ModPow(x2, (P + 3) / 8, P);
            if (!Mod(x * x - x2).IsZero) x = Mod(x * SqrtM1);
            if (!Mod(x * x - x2).IsZero) throw new ArgumentException("ponto inválido");
            if ((int)(x % 2) != sign) x = P - x;
            return x;
        }

        static BigInteger[] MakeBase()
        {
            var y = Mod(4 * Inv(5));
            var x = RecoverX(y, 0);
            return new[] { x, y, BigInteger.One, Mod(x * y) };
        }

        static BigInteger[] Add(BigInteger[] p, BigInteger[] q)
        {
            var a = Mod((p[1] - p[0]) * (q[1] - q[0]));
            var b = Mod((p[1] + p[0]) * (q[1] + q[0]));
            var c = Mod(2 * p[3] * q[3] * D);
            var d = Mod(2 * p[2] * q[2]);
            BigInteger e = b - a, f = d - c, g = d + c, h = b + a;
            return new[] { Mod(e * f), Mod(g * h), Mod(f * g), Mod(e * h) };
        }

        static BigInteger[] Mul(BigInteger s, BigInteger[] p)
        {
            var q = new BigInteger[] { 0, 1, 1, 0 };
            while (s.Sign > 0)
            {
                if (!s.IsEven) q = Add(q, p);
                p = Add(p, p);
                s >>= 1;
            }
            return q;
        }

        static bool Equal(BigInteger[] p, BigInteger[] q)
        {
            return Mod(p[0] * q[2] - q[0] * p[2]).IsZero && Mod(p[1] * q[2] - q[1] * p[2]).IsZero;
        }

        static byte[] Compress(BigInteger[] p)
        {
            var zi = Inv(p[2]);
            var x = Mod(p[0] * zi); var y = Mod(p[1] * zi);
            return ToLe(y | ((x & 1) << 255));
        }

        static BigInteger[] Decompress(byte[] s)
        {
            if (s.Length != 32) throw new ArgumentException("ponto inválido");
            var y = FromLe(s);
            int sign = (int)(y >> 255);
            y &= (BigInteger.One << 255) - 1;
            if (y >= P) throw new ArgumentException("ponto inválido");
            var x = RecoverX(y, sign);
            return new[] { x, y, BigInteger.One, Mod(x * y) };
        }

        public static bool PontoValido(byte[] s)
        {
            try { Decompress(s); return true; } catch (Exception) { return false; }
        }

        static BigInteger FromLe(byte[] b)
        {
            var t = new byte[b.Length + 1];
            Array.Copy(b, t, b.Length);
            return new BigInteger(t);
        }

        static byte[] ToLe(BigInteger v)
        {
            var raw = v.ToByteArray();
            var o = new byte[32];
            Array.Copy(raw, o, Math.Min(32, raw.Length));
            return o;
        }

        static byte[] Sha512(params byte[][] parts)
        {
            using (var h = SHA512.Create())
            {
                var all = parts.SelectMany(x => x).ToArray();
                return h.ComputeHash(all);
            }
        }

        static BigInteger Secret(byte[] seed, out byte[] prefix)
        {
            var h = Sha512(seed);
            var a = h.Take(32).ToArray();
            a[0] &= 248; a[31] &= 127; a[31] |= 64;
            prefix = h.Skip(32).ToArray();
            return FromLe(a);
        }

        public static byte[] PublicKey(byte[] seed)
        {
            byte[] prefix;
            return Compress(Mul(Secret(seed, out prefix), G));
        }

        public static byte[] Sign(byte[] seed, byte[] msg)
        {
            byte[] prefix;
            var a = Secret(seed, out prefix);
            var A = Compress(Mul(a, G));
            var r = ModL(FromLe(Sha512(prefix, msg)));
            var R = Compress(Mul(r, G));
            var k = ModL(FromLe(Sha512(R, A, msg)));
            var s = ModL(r + k * a);
            return R.Concat(ToLe(s)).ToArray();
        }

        public static bool Verify(byte[] pub, byte[] msg, byte[] sig)
        {
            try
            {
                if (sig.Length != 64) return false;
                var A = Decompress(pub);
                var Rb = sig.Take(32).ToArray();
                var R = Decompress(Rb);
                var s = FromLe(sig.Skip(32).ToArray());
                if (s >= L) return false;
                var k = ModL(FromLe(Sha512(Rb, pub, msg)));
                return Equal(Mul(s, G), Add(R, Mul(k, A)));
            }
            catch (ArgumentException) { return false; }
        }
    }

    // ------------------------------------------------------------------ chaves PEM
    public static class Pem
    {
        static readonly byte[] PrivPrefix = { 0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20 };
        static readonly byte[] PubPrefix = { 0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00 };

        static byte[] Body(string text, string kind)
        {
            var m = Regex.Match(text, "-----BEGIN " + kind + "-----(.*?)-----END " + kind + "-----", RegexOptions.Singleline);
            if (!m.Success) throw new InvalidDataException("Arquivo não é uma chave " + (kind == "PRIVATE KEY" ? "privada" : "pública") + " (PEM)");
            return Convert.FromBase64String(Regex.Replace(m.Groups[1].Value, "\\s", ""));
        }

        public static byte[] PrivateSeed(string text)
        {
            var der = Body(text, "PRIVATE KEY");
            if (der.Length != 48 || !der.Take(16).SequenceEqual(PrivPrefix))
                throw new InvalidDataException("A chave privada não é do tipo Ed25519 do Vision IA");
            return der.Skip(16).ToArray();
        }

        public static byte[] PublicRaw(string text)
        {
            var der = Body(text, "PUBLIC KEY");
            if (der.Length != 44 || !der.Take(12).SequenceEqual(PubPrefix))
                throw new InvalidDataException("A chave pública não é do tipo Ed25519");
            return der.Skip(12).ToArray();
        }
    }

    // ------------------------------------------------------------------ licença
    public class Licenca
    {
        public static readonly string[] Modulos = { "CORE", "FACE", "LPR", "FLOW", "HEATMAP" };
        public static readonly Dictionary<string, string[]> Planos = new Dictionary<string, string[]>
        {
            { "core", new[] { "CORE" } },
            { "seguranca", new[] { "CORE", "FACE", "LPR" } },
            { "varejo", new[] { "CORE", "FLOW", "HEATMAP" } },
            { "estacionamento", new[] { "CORE", "LPR", "FLOW" } },
            { "completo", new[] { "CORE", "FACE", "LPR", "FLOW", "HEATMAP" } },
        };
        // Chave pública desta versão do Vision IA (app/licenca_publica.pem), colocada na montagem
        public const string ChavePublicaPadrao = "__CHAVE_PUBLICA__";

        public string Id, Instalacao, Cliente, Documento = "", Plano, Vencimento, Emitida, Observacoes = "";
        public List<string> Mods = new List<string>();
        public int Cameras, CamerasIA, Usuarios = 20, Empresas = 1;
        // Vision Face: null = todos os recursos (igual ao scripts/licencas.py sem --face-recursos); 0 = sem limite
        public static readonly string[] RecursosFace = { "DETECTION", "VERIFICATION", "IDENTIFICATION", "TRACKING", "ALERTS", "FORENSICS", "DATABASE" };
        public List<string> FaceRecursos;
        public int FaceCameras, FaceCadastros;
        // Licença de central (código VIC1- no lugar do código da instalação): chave pública da Central e identificador
        public string ChaveCentral = "", Central = "";
        public int Servidores, Tolerancia = 30;
        public bool EhCentral { get { return (Instalacao ?? "").Trim().StartsWith("VIC1-", StringComparison.Ordinal); } }

        public static bool CodigoValido(string c) { return Regex.IsMatch(c ?? "", "^VIA-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}$"); }

        public static string NovoId(string prefixo = "LIC-")
        {
            var b = new byte[5];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(b);
            return prefixo + string.Concat(b.Select(x => x.ToString("X2")));
        }

        // Código da Central: "VIC1-" + chave pública Ed25519 (32 bytes) em base64url, igual a app/protocolo/cadeia_licenca.py
        public static byte[] LerCodigoCentral(string c)
        {
            c = (c ?? "").Trim();
            if (!Regex.IsMatch(c, "^VIC1-[A-Za-z0-9_-]{43}$"))
                throw new InvalidDataException("Código da Central inválido: copie o código inteiro (VIC1-...) da tela Licenciamento da Central");
            byte[] pub;
            try { pub = Convert.FromBase64String(c.Substring(5).Replace('-', '+').Replace('_', '/') + "="); }
            catch (FormatException) { throw new InvalidDataException("Código da Central inválido"); }
            if (pub.Length != 32 || !Ed25519.PontoValido(pub)) throw new InvalidDataException("Código da Central inválido");
            return pub;
        }

        public static string B64Url(byte[] b) { return Convert.ToBase64String(b).TrimEnd('=').Replace('+', '-').Replace('/', '_'); }

        public static string IdCentral(byte[] pub)
        {
            using (var sha = SHA256.Create())
            {
                var h = string.Concat(sha.ComputeHash(pub).Take(6).Select(x => x.ToString("X2")));
                return "VIC-" + h.Substring(0, 4) + "-" + h.Substring(4, 4) + "-" + h.Substring(8, 4);
            }
        }

        // Para o nome do arquivo e o histórico: o identificador curto da Central ou o código da instalação
        public string Destino { get { return EhCentral ? Central : Instalacao; } }

        // Mesmo formato do Python: json.dumps(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        public static string Str(string s)
        {
            var sb = new StringBuilder("\"");
            foreach (var ch in s ?? "")
            {
                switch (ch)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    default:
                        if (ch < 0x20) sb.Append("\\u").Append(((int)ch).ToString("x4"));
                        else sb.Append(ch);
                        break;
                }
            }
            return sb.Append('"').ToString();
        }

        public string Canonico()
        {
            var mods = Mods.OrderBy(m => m, StringComparer.Ordinal)
                .Select(m => Str(m) + ":{" + (m == "FACE" ? Face() : "") + "\"vencimento\":" + Str(Vencimento) + "}");
            var inv = CultureInfo.InvariantCulture;
            if (EhCentral)   // vision-ia-licenca-central/1 (chaves em ordem alfabética, como sort_keys=True)
                return "{\"central\":" + Str(Central)
                    + ",\"chave_central\":" + Str(ChaveCentral)
                    + ",\"cliente\":{\"documento\":" + Str(Documento) + ",\"nome\":" + Str(Cliente) + "}"
                    + ",\"emitida\":" + Str(Emitida)
                    + ",\"id\":" + Str(Id)
                    + ",\"max_cameras\":" + Cameras.ToString(inv)
                    + ",\"max_cameras_ia\":" + CamerasIA.ToString(inv)
                    + ",\"max_empresas\":" + Empresas.ToString(inv)
                    + ",\"max_servidores\":" + Servidores.ToString(inv)
                    + ",\"max_usuarios\":" + Usuarios.ToString(inv)
                    + ",\"modulos\":{" + string.Join(",", mods) + "}"
                    + ",\"observacoes\":" + Str(Observacoes)
                    + ",\"plano\":" + Str(Plano)
                    + ",\"tipo\":\"central\""
                    + ",\"tolerancia_dias\":" + Tolerancia.ToString(inv)
                    + ",\"vencimento\":" + Str(Vencimento) + "}";
            // Chaves em ordem alfabética (ordinal), como sort_keys=True
            return "{\"cliente\":{\"documento\":" + Str(Documento) + ",\"nome\":" + Str(Cliente) + "}"
                + ",\"emitida\":" + Str(Emitida)
                + ",\"id\":" + Str(Id)
                + ",\"instalacao\":" + Str(Instalacao)
                + ",\"max_cameras\":" + Cameras.ToString(CultureInfo.InvariantCulture)
                + ",\"max_cameras_ia\":" + CamerasIA.ToString(CultureInfo.InvariantCulture)
                + ",\"max_empresas\":" + Empresas.ToString(CultureInfo.InvariantCulture)
                + ",\"max_usuarios\":" + Usuarios.ToString(CultureInfo.InvariantCulture)
                + ",\"modulos\":{" + string.Join(",", mods) + "}"
                + ",\"observacoes\":" + Str(Observacoes)
                + ",\"plano\":" + Str(Plano)
                + ",\"vencimento\":" + Str(Vencimento) + "}";
        }

        // Campos extras do módulo FACE, em ordem alfabética (antes de "vencimento"), como sort_keys=True
        string Face()
        {
            var sb = new StringBuilder();
            if (FaceCadastros > 0) sb.Append("\"max_cadastros\":").Append(FaceCadastros.ToString(CultureInfo.InvariantCulture)).Append(',');
            if (FaceCameras > 0) sb.Append("\"max_cameras\":").Append(FaceCameras.ToString(CultureInfo.InvariantCulture)).Append(',');
            if (FaceRecursos != null) sb.Append("\"recursos\":[").Append(string.Join(",", FaceRecursos.Select(Str))).Append("],");
            return sb.ToString();
        }

        public void Validar()
        {
            if (EhCentral)
            {
                var pub = LerCodigoCentral(Instalacao);
                ChaveCentral = B64Url(pub);
                Central = IdCentral(pub);
                Instalacao = "VIC1-" + ChaveCentral;
                if (Servidores < 0) throw new InvalidDataException("Número de servidores inválido (0 = sem limite)");
                if (Tolerancia < 1 || Tolerancia > 365) throw new InvalidDataException("Dias sem a Central: de 1 a 365");
            }
            else
            {
                Instalacao = (Instalacao ?? "").Trim().ToUpperInvariant();
                if (!CodigoValido(Instalacao))
                    throw new InvalidDataException("Código inválido: o da instalação é VIA-XXXX-XXXX-XXXX; o da Central começa com VIC1-");
            }
            if (string.IsNullOrWhiteSpace(Cliente)) throw new InvalidDataException("Informe o nome do cliente");
            Cliente = Cliente.Trim();
            Documento = (Documento ?? "").Trim();
            Observacoes = (Observacoes ?? "").Trim();
            if (Cameras < 1) throw new InvalidDataException("Informe o número de câmeras");
            if (Usuarios < 1 || Empresas < 1 || CamerasIA < 0) throw new InvalidDataException("Limites inválidos");
            DateTime d;
            if (!DateTime.TryParseExact(Vencimento, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out d))
                throw new InvalidDataException("Vencimento inválido");
            if (!Mods.Contains("CORE")) Mods.Insert(0, "CORE");
            Mods = Mods.Distinct().Where(m => Modulos.Contains(m)).ToList();
            if (string.IsNullOrWhiteSpace(Plano)) Plano = "Personalizado";
            if (FaceCameras < 0 || FaceCadastros < 0) throw new InvalidDataException("Limites do Vision Face inválidos");
            if (FaceRecursos != null)
            {
                FaceRecursos = FaceRecursos.Select(r => r.Trim().ToUpperInvariant()).Select(r => r.StartsWith("FACE_") ? r.Substring(5) : r)
                    .Where(r => r.Length > 0).Distinct().ToList();
                var ruins = FaceRecursos.Where(r => !RecursosFace.Contains(r)).ToList();
                if (ruins.Count > 0) throw new InvalidDataException("Recursos do Vision Face desconhecidos: " + string.Join(", ", ruins));
                if (FaceRecursos.Count == 0) throw new InvalidDataException("Escolha ao menos um recurso do Vision Face");
            }
        }

        // Gera o arquivo .vlic; confere a chave e a própria assinatura antes de gravar
        public string Gerar(byte[] seed, byte[] chavePublicaEsperada)
        {
            Validar();
            var pub = Ed25519.PublicKey(seed);
            if (chavePublicaEsperada != null && !pub.SequenceEqual(chavePublicaEsperada))
                throw new InvalidDataException("Esta chave privada não corresponde à chave pública do Vision IA. "
                    + "As licenças geradas com ela seriam recusadas pelo sistema.");
            if (string.IsNullOrEmpty(Id)) Id = NovoId(EhCentral ? "LCC-" : "LIC-");
            Emitida = DateTime.Now.ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
            var dados = Canonico();
            var msg = new UTF8Encoding(false).GetBytes(dados);
            var sig = Ed25519.Sign(seed, msg);
            if (!Ed25519.Verify(pub, msg, sig)) throw new InvalidOperationException("Falha ao conferir a assinatura gerada");
            var formato = EhCentral ? "vision-ia-licenca-central/1" : "vision-ia-licenca/1";
            return "{\n \"formato\": \"" + formato + "\",\n \"dados\": " + dados + ",\n \"assinatura\": \""
                + Convert.ToBase64String(sig) + "\"\n}\n";
        }
    }

    // ------------------------------------------------------------------ histórico (planilha CSV)
    public static class Historico
    {
        public static readonly string[] Colunas = { "emitida", "cliente", "documento", "instalacao", "plano", "modulos", "cameras",
            "cameras_ia", "usuarios", "empresas", "vencimento", "licenca", "arquivo", "observacoes", "servidores", "tolerancia_dias" };
        const int ColunasMinimas = 13;   // planilhas de versões anteriores (sem as colunas da licença de central)

        static string Csv(string v)
        {
            v = v ?? "";
            return (v.IndexOfAny(new[] { ';', '"', '\n', '\r' }) >= 0) ? "\"" + v.Replace("\"", "\"\"") + "\"" : v;
        }

        public static void Adicionar(string arquivoCsv, Licenca l, string vlic)
        {
            bool novo = !File.Exists(arquivoCsv);
            var linha = string.Join(";", new[] { l.Emitida, l.Cliente, l.Documento, l.Instalacao, l.Plano, string.Join(",", l.Mods),
                l.Cameras.ToString(), l.CamerasIA.ToString(), l.Usuarios.ToString(), l.Empresas.ToString(), l.Vencimento, l.Id, vlic,
                l.Observacoes, l.EhCentral ? l.Servidores.ToString() : "", l.EhCentral ? l.Tolerancia.ToString() : "" }.Select(Csv));
            using (var w = new StreamWriter(arquivoCsv, true, new UTF8Encoding(novo)))
            {
                if (novo) w.WriteLine(string.Join(";", Colunas));
                w.WriteLine(linha);
            }
        }

        public static List<string[]> Ler(string arquivoCsv)
        {
            var rows = new List<string[]>();
            if (!File.Exists(arquivoCsv)) return rows;
            var text = File.ReadAllText(arquivoCsv, Encoding.UTF8);
            var row = new List<string>(); var cur = new StringBuilder(); bool q = false;
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (q)
                {
                    if (c == '"' && i + 1 < text.Length && text[i + 1] == '"') { cur.Append('"'); i++; }
                    else if (c == '"') q = false;
                    else cur.Append(c);
                }
                else if (c == '"') q = true;
                else if (c == ';') { row.Add(cur.ToString()); cur.Clear(); }
                else if (c == '\n') { row.Add(cur.ToString().TrimEnd('\r')); cur.Clear(); rows.Add(row.ToArray()); row = new List<string>(); }
                else cur.Append(c);
            }
            if (cur.Length > 0 || row.Count > 0) { row.Add(cur.ToString()); rows.Add(row.ToArray()); }
            return rows.Skip(1).Where(r => r.Length >= ColunasMinimas).ToList();
        }
    }

    // ------------------------------------------------------------------ janela
    public class Principal : Form
    {
        static readonly Color Bg = Color.FromArgb(10, 17, 30), PanelC = Color.FromArgb(17, 27, 46), Borda = Color.FromArgb(34, 50, 79),
            Texto = Color.FromArgb(228, 235, 246), Apagado = Color.FromArgb(140, 155, 180), Azul = Color.FromArgb(47, 129, 247),
            Verde = Color.FromArgb(63, 185, 80), Vermelho = Color.FromArgb(248, 81, 73), Laranja = Color.FromArgb(227, 162, 26);

        readonly string pasta, csv, config;
        string arquivoChave; byte[] seed; readonly byte[] chavePublica;

        readonly TextBox codigo = new TextBox(), cliente = new TextBox(), documento = new TextBox(), obs = new TextBox(), busca = new TextBox();
        readonly ComboBox plano = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
        readonly Dictionary<string, CheckBox> mods = new Dictionary<string, CheckBox>();
        readonly Dictionary<string, CheckBox> recFace = new Dictionary<string, CheckBox>();
        readonly NumericUpDown faceCameras = Num(0, 0), faceCadastros = Num(0, 0);
        FlowLayoutPanel linhaFace;
        readonly NumericUpDown cameras = Num(16, 1), camerasIA = Num(0, 0), usuarios = Num(20, 1), empresas = Num(1, 1);
        readonly NumericUpDown servidores = Num(0, 0), tolerancia = Num(30, 1);
        FlowLayoutPanel linhaCentral;
        readonly DateTimePicker venc = new DateTimePicker { Format = DateTimePickerFormat.Short, Width = 130 };
        readonly Label chaveInfo = new Label { AutoSize = true }, resultado = new Label { AutoSize = true, MaximumSize = new Size(820, 0) };
        readonly ListView lista = new ListView();
        readonly ToolTip dica = new ToolTip();
        readonly Button abrirPasta;
        bool mudandoPlano;

        static readonly string[] NomesPlanos = { "Completo", "Segurança (Core + Face + LPR)", "Varejo (Core + Flow + Heatmap)",
            "Estacionamento (Core + LPR + Flow)", "Core (só câmeras)", "Personalizado" };
        static readonly string[] ChavesPlanos = { "completo", "seguranca", "varejo", "estacionamento", "core", "personalizado" };

        static NumericUpDown Num(int v, int min)
        {
            return new NumericUpDown { Minimum = min, Maximum = 100000, Value = v, Width = 90, BackColor = PanelC, ForeColor = Texto, BorderStyle = BorderStyle.FixedSingle };
        }

        Button Btn(string t, bool primario = false)
        {
            var b = new Button { Text = t, AutoSize = true, FlatStyle = FlatStyle.Flat, BackColor = primario ? Azul : PanelC, ForeColor = Color.White,
                Padding = new Padding(10, 4, 10, 4), Margin = new Padding(0, 0, 8, 0), Cursor = Cursors.Hand };
            b.FlatAppearance.BorderColor = primario ? Azul : Borda;
            return b;
        }

        Label Rot(string t) { return new Label { Text = t, AutoSize = true, ForeColor = Apagado, Margin = new Padding(0, 8, 8, 2) }; }

        void Campo(TextBox t, int w) { t.Width = w; t.BackColor = PanelC; t.ForeColor = Texto; t.BorderStyle = BorderStyle.FixedSingle; }

        public Principal(string pasta)
        {
            this.pasta = pasta;
            csv = Path.Combine(pasta, "licencas-emitidas.csv");
            config = Path.Combine(pasta, "gerador.cfg");
            chavePublica = Pem.PublicRaw(Licenca.ChavePublicaPadrao);

            Text = "Vision IA - Gerador de Licenças";
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
            AutoScaleMode = AutoScaleMode.Dpi;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(1000, 870);
            MinimumSize = new Size(900, 660);
            BackColor = Bg; ForeColor = Texto;
            Font = new Font("Segoe UI", 9.5f);

            var raiz = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(18, 12, 18, 14), ColumnCount = 1, RowCount = 6 };
            for (int i = 0; i < 4; i++) raiz.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            raiz.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            raiz.RowStyles.Add(new RowStyle(SizeType.AutoSize));

            // Cabeçalho: logotipo + título
            var topo = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0, 0, 0, 6) };
            try
            {
                var res = Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png");
                if (res != null)
                {
                    var img = Image.FromStream(res);
                    topo.Controls.Add(new PictureBox { Image = img, SizeMode = PictureBoxSizeMode.Zoom, Size = new Size(img.Width * 60 / img.Height, 60), Margin = new Padding(0, 0, 14, 0) });
                }
            }
            catch (Exception) { }
            topo.Controls.Add(new Label { Text = "Gerador de Licenças", AutoSize = true, Font = new Font("Segoe UI", 15f, FontStyle.Bold), Margin = new Padding(0, 16, 0, 0) });
            raiz.Controls.Add(topo);

            // Chave privada
            var linhaChave = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0, 0, 0, 8) };
            var trocar = Btn("Escolher chave…");
            trocar.Click += (o, e) => EscolherChave();
            linhaChave.Controls.Add(chaveInfo);
            linhaChave.Controls.Add(trocar);
            chaveInfo.Margin = new Padding(0, 7, 12, 0);
            raiz.Controls.Add(linhaChave);

            // Formulário
            var form = new TableLayoutPanel { AutoSize = true, ColumnCount = 4, Dock = DockStyle.Fill, BackColor = PanelC, Padding = new Padding(14, 6, 14, 12), Margin = new Padding(0, 0, 0, 8) };
            form.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));

            // Código da instalação (VIA-...) ou da Central (VIC1-..., diferencia maiúsculas: não converter)
            Campo(codigo, 430); codigo.Font = new Font("Consolas", 10f);
            dica.SetToolTip(codigo, "Código da instalação (VIA-XXXX-XXXX-XXXX) ou da Central de Infraestrutura (VIC1-...)");
            var colar = Btn("Colar");
            colar.Click += (o, e) => { if (Clipboard.ContainsText()) codigo.Text = Clipboard.GetText().Trim(); };
            var linhaCod = Linha(codigo, colar);
            Campo(cliente, 260); Campo(documento, 170); Campo(obs, 300);
            plano.Items.AddRange(NomesPlanos); plano.Width = 230; plano.BackColor = PanelC; plano.ForeColor = Texto; plano.FlatStyle = FlatStyle.Flat;
            plano.SelectedIndexChanged += (o, e) => AplicarPlano();

            var linhaMods = new FlowLayoutPanel { AutoSize = true, WrapContents = true, Margin = new Padding(0, 4, 0, 0) };
            foreach (var m in Licenca.Modulos)
            {
                var cb = new CheckBox { Text = Nome(m), AutoSize = true, ForeColor = Texto, Margin = new Padding(0, 4, 14, 0) };
                if (m == "CORE") { cb.Checked = true; cb.Enabled = false; }
                cb.CheckedChanged += (o, e) => { if (!mudandoPlano) plano.SelectedIndex = Array.IndexOf(ChavesPlanos, "personalizado"); };
                mods[m] = cb; linhaMods.Controls.Add(cb);
            }

            // Recursos do Vision Face (todos marcados = licença com todos os recursos)
            linhaFace = new FlowLayoutPanel { AutoSize = true, WrapContents = true, Margin = new Padding(0, 4, 0, 0) };
            foreach (var rf in Licenca.RecursosFace)
            {
                var cb = new CheckBox { Text = rf.Substring(0, 1) + rf.Substring(1).ToLowerInvariant(), Checked = true, AutoSize = true, ForeColor = Texto, Margin = new Padding(0, 4, 12, 0) };
                recFace[rf] = cb; linhaFace.Controls.Add(cb);
            }
            linhaFace.Controls.Add(new Label { Text = "Câmeras Face (0 = sem limite)", AutoSize = true, ForeColor = Apagado, Margin = new Padding(8, 7, 6, 0) });
            linhaFace.Controls.Add(faceCameras);
            linhaFace.Controls.Add(new Label { Text = "Cadastros (0 = sem limite)", AutoSize = true, ForeColor = Apagado, Margin = new Padding(8, 7, 6, 0) });
            linhaFace.Controls.Add(faceCadastros);
            mods["FACE"].CheckedChanged += (o, e) => linhaFace.Enabled = mods["FACE"].Checked;

            // Licença de central: só com código VIC1- (o total vale para todos os servidores ligados à Central)
            tolerancia.Maximum = 365;
            linhaCentral = new FlowLayoutPanel { AutoSize = true, WrapContents = true, Margin = new Padding(0, 4, 0, 0) };
            linhaCentral.Controls.Add(new Label { Text = "Servidores (0 = sem limite)", AutoSize = true, ForeColor = Apagado, Margin = new Padding(0, 7, 6, 0) });
            linhaCentral.Controls.Add(servidores);
            linhaCentral.Controls.Add(new Label { Text = "Dias que cada servidor funciona sem falar com a Central", AutoSize = true, ForeColor = Apagado, Margin = new Padding(14, 7, 6, 0) });
            linhaCentral.Controls.Add(tolerancia);
            linhaCentral.Enabled = false;
            codigo.TextChanged += (o, e) => linhaCentral.Enabled = codigo.Text.Trim().StartsWith("VIC1-", StringComparison.Ordinal);

            venc.Value = DateTime.Today.AddYears(1);
            var mais30 = Btn("+30 dias"); mais30.Click += (o, e) => venc.Value = DateTime.Today.AddDays(30);
            var mais1 = Btn("+1 ano"); mais1.Click += (o, e) => venc.Value = DateTime.Today.AddYears(1);
            var mais2 = Btn("+2 anos"); mais2.Click += (o, e) => venc.Value = DateTime.Today.AddYears(2);

            int r = 0;
            Add(form, Rot("Código (instalação ou Central)"), 0, r); Add(form, linhaCod, 1, r);
            Add(form, Rot("Plano"), 2, r); Add(form, plano, 3, r); r++;
            Add(form, Rot("Cliente"), 0, r); Add(form, cliente, 1, r);
            Add(form, Rot("CPF / CNPJ"), 2, r); Add(form, documento, 3, r); r++;
            Add(form, Rot("Módulos"), 0, r); Add(form, linhaMods, 1, r); form.SetColumnSpan(linhaMods, 3); r++;
            Add(form, Rot("Recursos do Face"), 0, r); Add(form, linhaFace, 1, r); form.SetColumnSpan(linhaFace, 3); r++;
            Add(form, Rot("Licença de central"), 0, r); Add(form, linhaCentral, 1, r); form.SetColumnSpan(linhaCentral, 3); r++;
            Add(form, Rot("Câmeras"), 0, r); Add(form, cameras, 1, r);
            Add(form, Rot("Câmeras com IA (0 = todas)"), 2, r); Add(form, camerasIA, 3, r); dica.SetToolTip(camerasIA, "Quantas câmeras podem usar analíticos (0 = todas)"); r++;
            Add(form, Rot("Usuários"), 0, r); Add(form, usuarios, 1, r);
            Add(form, Rot("Empresas"), 2, r); Add(form, empresas, 3, r); r++;
            var linhaVenc = Linha(venc, mais30, mais1, mais2);
            Add(form, Rot("Vencimento"), 0, r); Add(form, linhaVenc, 1, r); form.SetColumnSpan(linhaVenc, 3); r++;
            Add(form, Rot("Observações"), 0, r); Add(form, obs, 1, r); form.SetColumnSpan(obs, 3); obs.Width = 520; r++;

            var gerar = Btn("Gerar licença", true);
            gerar.Font = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            gerar.Click += (o, e) => Gerar();
            var limpar = Btn("Limpar");
            limpar.Click += (o, e) => Limpar();
            abrirPasta = Btn("Abrir pasta das licenças");
            abrirPasta.Click += (o, e) => AbrirPasta(null);
            var acoes = Linha(gerar, limpar, abrirPasta);
            acoes.Margin = new Padding(0, 12, 0, 0);
            Add(form, acoes, 0, r); form.SetColumnSpan(acoes, 4); r++;
            resultado.Margin = new Padding(0, 10, 0, 0);
            Add(form, resultado, 0, r); form.SetColumnSpan(resultado, 4);
            raiz.Controls.Add(form);

            // Histórico
            var cab = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0, 6, 0, 4) };
            cab.Controls.Add(new Label { Text = "Licenças emitidas", AutoSize = true, Font = new Font("Segoe UI", 11f, FontStyle.Bold), Margin = new Padding(0, 4, 16, 0) });
            Campo(busca, 240);
            busca.TextChanged += (o, e) => CarregarLista();
            cab.Controls.Add(new Label { Text = "Buscar:", AutoSize = true, ForeColor = Apagado, Margin = new Padding(0, 7, 6, 0) });
            cab.Controls.Add(busca);
            raiz.Controls.Add(cab);

            lista.View = View.Details; lista.FullRowSelect = true; lista.Dock = DockStyle.Fill; lista.HideSelection = false;
            lista.BackColor = PanelC; lista.ForeColor = Texto; lista.BorderStyle = BorderStyle.FixedSingle;
            foreach (var c in new[] { "Emitida|115", "Cliente|180", "Código|145", "Plano|105", "Módulos|150", "Câmeras|60", "Vencimento|85", "Situação|120" })
                lista.Columns.Add(c.Split('|')[0], int.Parse(c.Split('|')[1]));
            lista.DoubleClick += (o, e) => Renovar();
            raiz.Controls.Add(lista);
            raiz.Controls.Add(new Label { Text = "Dois cliques numa licença preenchem o formulário para renovar ou ampliar. O histórico também fica em licencas-emitidas.csv (abre no Excel).",
                AutoSize = true, ForeColor = Apagado, Margin = new Padding(0, 6, 0, 0) });

            Controls.Add(raiz);
            plano.SelectedIndex = 0;
            CarregarChave();
            CarregarLista();
        }

        static FlowLayoutPanel Linha(params Control[] cs)
        {
            var f = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0, 4, 0, 0) };
            foreach (var c in cs) { c.Margin = new Padding(0, 0, 8, 0); f.Controls.Add(c); }
            return f;
        }

        static void Add(TableLayoutPanel t, Control c, int col, int row) { if (!(c is Label)) c.Margin = new Padding(c.Margin.Left, 4, 12, 0); t.Controls.Add(c, col, row); }

        static string Nome(string m)
        {
            switch (m)
            {
                case "CORE": return "Core (câmeras, eventos, usuários)";
                case "FACE": return "Face";
                case "LPR": return "LPR (placas)";
                case "FLOW": return "Flow (contagem)";
                default: return "Heatmap";
            }
        }

        void AplicarPlano()
        {
            var k = ChavesPlanos[Math.Max(0, plano.SelectedIndex)];
            string[] ms;
            if (!Licenca.Planos.TryGetValue(k, out ms)) return;
            mudandoPlano = true;
            foreach (var kv in mods) kv.Value.Checked = ms.Contains(kv.Key);
            mudandoPlano = false;
        }

        // ---- chave privada
        void CarregarChave()
        {
            var junto = Path.Combine(pasta, "chave_privada.pem");
            var salvo = File.Exists(config) ? File.ReadAllText(config).Trim() : "";
            arquivoChave = File.Exists(junto) ? junto : (File.Exists(salvo) ? salvo : null);
            seed = null;
            if (arquivoChave == null && ChaveEmbutida() != null)
            {
                try
                {
                    var e = Pem.PrivateSeed(ChaveEmbutida());
                    if (Ed25519.PublicKey(e).SequenceEqual(chavePublica))
                    {
                        seed = e;
                        MostrarChave("✔ Chave do fornecedor embutida neste Gerador (pronto para emitir)", Verde);
                        return;
                    }
                    MostrarChave("A chave embutida neste Gerador não corresponde à desta versão do Vision IA", Vermelho);
                    return;
                }
                catch (Exception ex) { MostrarChave("Chave embutida inválida: " + ex.Message, Vermelho); return; }
            }
            if (arquivoChave == null)
            {
                MostrarChave("Chave privada não encontrada. Coloque chave_privada.pem nesta pasta ou clique em \"Escolher chave…\".", Vermelho);
                return;
            }
            try
            {
                var s = Pem.PrivateSeed(File.ReadAllText(arquivoChave));
                if (!Ed25519.PublicKey(s).SequenceEqual(chavePublica))
                {
                    MostrarChave("Esta chave não corresponde à desta versão do Vision IA (" + Curto(arquivoChave) + ")", Vermelho);
                    return;
                }
                seed = s;
                MostrarChave("✔ Chave do fornecedor carregada (" + Curto(arquivoChave) + ")", Verde);
            }
            catch (Exception ex) { MostrarChave("Chave inválida: " + ex.Message, Vermelho); }
        }

        // Chave privada embutida na montagem do fornecedor (VISIONIA_CHAVE_EMBUTIDA no build_gerador.sh).
        // A montagem pública (CI, GitHub) não leva chave nenhuma: aí vale o arquivo chave_privada.pem.
        public static string ChaveEmbutida()
        {
            using (var r = Assembly.GetExecutingAssembly().GetManifestResourceStream("chave_privada.pem"))
            {
                if (r == null) return null;
                using (var t = new StreamReader(r)) return t.ReadToEnd();
            }
        }

        void MostrarChave(string t, Color c) { chaveInfo.Text = t; chaveInfo.ForeColor = c; dica.SetToolTip(chaveInfo, arquivoChave ?? ""); }

        string Curto(string arq)
        {
            if (string.Equals(Path.GetDirectoryName(Path.GetFullPath(arq)), Path.GetFullPath(pasta), StringComparison.OrdinalIgnoreCase))
                return Path.GetFileName(arq) + " nesta pasta";
            return arq.Length <= 60 ? arq : "…" + arq.Substring(arq.Length - 58);
        }

        static string RotuloPlano(string k)
        {
            var i = Array.IndexOf(ChavesPlanos, (k ?? "").ToLowerInvariant());
            return i >= 0 ? NomesPlanos[i].Split(' ')[0] : k;
        }

        void EscolherChave()
        {
            using (var d = new OpenFileDialog { Title = "Chave privada do fornecedor", Filter = "Chave privada (*.pem)|*.pem|Todos os arquivos|*.*" })
            {
                if (d.ShowDialog(this) != DialogResult.OK) return;
                try { File.WriteAllText(config, d.FileName); } catch (Exception) { }
                var junto = Path.Combine(pasta, "chave_privada.pem");
                if (File.Exists(junto) && !string.Equals(Path.GetFullPath(junto), Path.GetFullPath(d.FileName), StringComparison.OrdinalIgnoreCase))
                    MessageBox.Show(this, "Já existe uma chave_privada.pem na pasta do programa; ela tem preferência.", Text);
                CarregarChave();
            }
        }

        // ---- gerar
        void Gerar()
        {
            resultado.Text = "";
            if (seed == null) { MessageBox.Show(this, chaveInfo.Text, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning); return; }
            var l = new Licenca
            {
                Instalacao = codigo.Text, Cliente = cliente.Text, Documento = documento.Text, Observacoes = obs.Text,
                Plano = ChavesPlanos[Math.Max(0, plano.SelectedIndex)] == "personalizado" ? "Personalizado" : ChavesPlanos[plano.SelectedIndex],
                Mods = mods.Where(kv => kv.Value.Checked).Select(kv => kv.Key).ToList(),
                Cameras = (int)cameras.Value, CamerasIA = (int)camerasIA.Value, Usuarios = (int)usuarios.Value, Empresas = (int)empresas.Value,
                Vencimento = venc.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                FaceRecursos = recFace.Values.All(c => c.Checked) ? null : recFace.Where(kv => kv.Value.Checked).Select(kv => kv.Key).ToList(),
                FaceCameras = (int)faceCameras.Value, FaceCadastros = (int)faceCadastros.Value,
                Servidores = (int)servidores.Value, Tolerancia = (int)tolerancia.Value,
            };
            try
            {
                if (venc.Value.Date < DateTime.Today &&
                    MessageBox.Show(this, "O vencimento já passou. Gerar mesmo assim?", Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
                var texto = l.Gerar(seed, chavePublica);
                var dir = Path.Combine(pasta, "Licenças emitidas");
                Directory.CreateDirectory(dir);
                var nome = Regex.Replace(l.Cliente, "[^0-9A-Za-zÀ-ÿ ._-]", "").Trim();
                if (nome.Length > 40) nome = nome.Substring(0, 40).Trim();
                var arq = Path.Combine(dir, (nome.Length > 0 ? nome + " - " : "") + (l.EhCentral ? "Central " : "") + l.Destino + " - até " + l.Vencimento + ".vlic");
                if (File.Exists(arq)) arq = Path.Combine(dir, Path.GetFileNameWithoutExtension(arq) + " (" + l.Id + ").vlic");
                File.WriteAllText(arq, texto, new UTF8Encoding(false));
                Historico.Adicionar(csv, l, arq);
                resultado.ForeColor = Verde;
                resultado.Text = l.EhCentral
                    ? "✔ Licença de central " + l.Id + " gerada para " + l.Cliente + " (Central " + l.Central + ": " + l.Cameras + " câmeras no total, "
                      + (l.Servidores > 0 ? l.Servidores + " servidores" : "servidores sem limite") + ", até " + venc.Value.ToString("dd/MM/yyyy") + ").\nArquivo: " + arq
                      + "\nEnvie esse arquivo ao cliente: ele instala na Central de Infraestrutura em Licenciamento → Instalar licença."
                    : "✔ Licença " + l.Id + " gerada para " + l.Cliente + " (" + string.Join(", ", l.Mods) + ", " + l.Cameras
                      + " câmeras, até " + venc.Value.ToString("dd/MM/yyyy") + ").\nArquivo: " + arq
                      + "\nEnvie esse arquivo ao cliente: ele instala em Gestão → Licenciamento → Instalar arquivo de licença.";
                CarregarLista();
                AbrirPasta(arq);
            }
            catch (Exception ex)
            {
                resultado.ForeColor = Vermelho;
                resultado.Text = "Não foi gerada: " + ex.Message;
            }
        }

        void AbrirPasta(string selecionar)
        {
            try
            {
                var dir = Path.Combine(pasta, "Licenças emitidas");
                Directory.CreateDirectory(dir);
                if (selecionar != null) Process.Start("explorer.exe", "/select,\"" + selecionar + "\"");
                else Process.Start("explorer.exe", "\"" + dir + "\"");
            }
            catch (Exception) { }
        }

        void Limpar()
        {
            codigo.Text = cliente.Text = documento.Text = obs.Text = "";
            cameras.Value = 16; camerasIA.Value = 0; usuarios.Value = 20; empresas.Value = 1; servidores.Value = 0; tolerancia.Value = 30;
            venc.Value = DateTime.Today.AddYears(1);
            plano.SelectedIndex = 0; resultado.Text = "";
            codigo.Focus();
        }

        // ---- histórico
        void CarregarLista()
        {
            lista.BeginUpdate();
            lista.Items.Clear();
            var f = busca.Text.Trim().ToLowerInvariant();
            List<string[]> rows;
            try { rows = Historico.Ler(csv); } catch (Exception) { rows = new List<string[]>(); }
            // Só a licença mais recente de cada instalação define a situação
            var ultima = new Dictionary<string, string>();
            foreach (var x in rows) ultima[x[3]] = x[11];
            foreach (var x in Enumerable.Reverse(rows))
            {
                if (f.Length > 0 && !string.Join(" ", x).ToLowerInvariant().Contains(f)) continue;
                DateTime v; string sit; Color cor = Texto;
                if (ultima[x[3]] != x[11]) { sit = "substituída"; cor = Apagado; }
                else if (DateTime.TryParseExact(x[10], "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out v))
                {
                    var dias = (v.Date - DateTime.Today).Days;
                    if (dias < 0) { sit = "vencida há " + (-dias) + " dia(s)"; cor = Vermelho; }
                    else if (dias <= 30) { sit = "vence em " + dias + " dia(s)"; cor = Laranja; }
                    else { sit = "ativa"; cor = Verde; }
                }
                else sit = "";
                var venceBr = x[10].Length == 10 ? x[10].Substring(8, 2) + "/" + x[10].Substring(5, 2) + "/" + x[10].Substring(0, 4) : x[10];
                var cod = x[3];
                if (cod.StartsWith("VIC1-", StringComparison.Ordinal))
                    try { cod = "Central " + Licenca.IdCentral(Licenca.LerCodigoCentral(cod)); } catch (Exception) { }
                var it = new ListViewItem(new[] { x[0], x[1], cod, RotuloPlano(x[4]), x[5], x[6], venceBr, sit }) { Tag = x, UseItemStyleForSubItems = false };
                it.SubItems[7].ForeColor = cor;
                lista.Items.Add(it);
            }
            lista.EndUpdate();
        }

        void Renovar()
        {
            if (lista.SelectedItems.Count == 0) return;
            var x = (string[])lista.SelectedItems[0].Tag;
            codigo.Text = x[3]; cliente.Text = x[1]; documento.Text = x[2]; obs.Text = x.Length > 13 ? x[13] : "";
            int n;
            if (int.TryParse(x[6], out n)) cameras.Value = Math.Max(1, n);
            if (int.TryParse(x[7], out n)) camerasIA.Value = Math.Max(0, n);
            if (int.TryParse(x[8], out n)) usuarios.Value = Math.Max(1, n);
            if (int.TryParse(x[9], out n)) empresas.Value = Math.Max(1, n);
            if (x.Length > 14 && int.TryParse(x[14], out n)) servidores.Value = Math.Max(0, n);
            if (x.Length > 15 && int.TryParse(x[15], out n)) tolerancia.Value = Math.Min(365, Math.Max(1, n));
            var idx = Array.IndexOf(ChavesPlanos, x[4].ToLowerInvariant());
            plano.SelectedIndex = idx >= 0 ? idx : Array.IndexOf(ChavesPlanos, "personalizado");
            mudandoPlano = true;
            var ms = x[5].Split(',');
            foreach (var kv in mods) kv.Value.Checked = kv.Key == "CORE" || ms.Contains(kv.Key);
            mudandoPlano = false;
            DateTime v;
            if (DateTime.TryParseExact(x[10], "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out v))
                venc.Value = (v < DateTime.Today ? DateTime.Today : v).AddYears(1);
            resultado.ForeColor = Apagado;
            resultado.Text = "Dados de " + x[1] + " carregados. Ajuste o que precisar e clique em Gerar licença (o vencimento foi estendido em 1 ano).";
        }
    }

    public static class Programa
    {
        static string Pasta()
        {
            var dir = Path.GetDirectoryName(Application.ExecutablePath);
            try
            {
                var t = Path.Combine(dir, ".teste-escrita");
                File.WriteAllText(t, ""); File.Delete(t);
                return dir;
            }
            catch (Exception)
            {
                var doc = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "Vision IA Licenças");
                Directory.CreateDirectory(doc);
                return doc;
            }
        }

        static string Arg(string[] a, string nome, string padrao = null)
        {
            var i = Array.IndexOf(a, nome);
            return i >= 0 && i + 1 < a.Length ? a[i + 1] : padrao;
        }

        static int Cli(string[] a)
        {
            try
            {
                var arqChave = Arg(a, "--chave");
                if (arqChave == null && (File.Exists("chave_privada.pem") || Principal.ChaveEmbutida() == null)) arqChave = "chave_privada.pem";
                var seed = Pem.PrivateSeed(arqChave != null ? File.ReadAllText(arqChave) : Principal.ChaveEmbutida());
                var pubArq = Arg(a, "--chave-publica");
                var pub = Pem.PublicRaw(pubArq != null ? File.ReadAllText(pubArq) : Licenca.ChavePublicaPadrao);
                var planoArg = (Arg(a, "--plano", "") ?? "").ToLowerInvariant();
                var modsArg = Arg(a, "--modulos");
                string[] ms;
                var l = new Licenca
                {
                    Instalacao = Arg(a, "--central") ?? Arg(a, "--instalacao"), Cliente = Arg(a, "--cliente"), Documento = Arg(a, "--documento", ""),
                    Plano = string.IsNullOrEmpty(planoArg) ? "Personalizado" : Arg(a, "--plano"), Observacoes = Arg(a, "--obs", ""),
                    Mods = modsArg != null ? modsArg.ToUpperInvariant().Split(',').Select(s => s.Trim()).ToList()
                         : (Licenca.Planos.TryGetValue(planoArg, out ms) ? ms.ToList() : new List<string>()),
                    Cameras = int.Parse(Arg(a, "--cameras", "0")), CamerasIA = int.Parse(Arg(a, "--cameras-ia", "0")),
                    Usuarios = int.Parse(Arg(a, "--usuarios", "20")), Empresas = int.Parse(Arg(a, "--empresas", "1")),
                    Vencimento = Arg(a, "--vencimento"),
                    FaceRecursos = Arg(a, "--face-recursos") != null ? Arg(a, "--face-recursos").Split(',').ToList() : null,
                    FaceCameras = int.Parse(Arg(a, "--face-cameras", "0")), FaceCadastros = int.Parse(Arg(a, "--face-cadastros", "0")),
                    Servidores = int.Parse(Arg(a, "--servidores", "0")), Tolerancia = int.Parse(Arg(a, "--tolerancia", "30")),
                };
                var texto = l.Gerar(seed, pub);
                var saida = Arg(a, "--saida", l.Destino + "_" + l.Id + ".vlic");
                File.WriteAllText(saida, texto, new UTF8Encoding(false));
                Console.WriteLine((l.EhCentral ? "Licença de central " : "Licença ") + l.Id + " gerada: " + saida);
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Erro: " + ex.Message);
                return 1;
            }
        }

        [STAThread]
        public static int Main(string[] args)
        {
            if (args.Contains("--emitir"))
            {
                try { Console.OutputEncoding = new UTF8Encoding(false); } catch (Exception) { }
                return Cli(args);
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new Principal(Pasta()));
            return 0;
        }
    }
}
