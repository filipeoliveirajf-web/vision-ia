// Vision IA — Serviço do Windows (substitui a tarefa agendada das versões anteriores).
//
// O que faz:
// - inicia o supervisor do Vision IA (python vision_ia.py --config ...), que por sua vez mantém o servidor rodando;
// - todos os processos ficam num "job" do Windows: se o serviço parar ou cair, nada fica sobrando;
// - parada controlada: avisa o servidor (arquivo de parada) e espera ele fechar as gravações e o banco antes de
//   encerrar; só força depois de 45 s;
// - vigia: pergunta ao servidor se ele responde (/api/info) a cada 20 s; travado por 2 minutos seguidos (depois
//   dos 5 minutos iniciais de carga), reinicia tudo de forma controlada e registra o motivo;
// - se o supervisor terminar sozinho, sobe de novo com espera crescente (5 s, 10 s, 20 s... até 2 min);
// - se o próprio serviço cair, o Windows o reinicia (ações de recuperação definidas na instalação);
// - registra tudo em <dados>\logs\servico.log e no Visualizador de Eventos (Aplicativo, origem "Vision IA");
// - grava a situação em <dados>\servico-estado.json (mostrada no painel do servidor).
//
// Uso: VisionIA-Servico.exe [--central] [--dados PASTA] [--console]
//   --central  serviço "Vision IA Central" (python -m central, dados em ProgramData\Vision IA Central,
//              central.env, vigia em https://127.0.0.1:<porta>/api/saude). Sem ele: o servidor Vision IA.
//   --console  roda nesta janela (teste), sem o Gerenciador de Serviços.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;

[assembly: System.Reflection.AssemblyTitle("Vision IA — Serviço")]
[assembly: System.Reflection.AssemblyProduct("Vision IA")]
[assembly: System.Reflection.AssemblyVersion("0.9.0.0")]
[assembly: System.Reflection.AssemblyFileVersion("0.9.0.0")]

namespace VisionIA
{
    static class Program
    {
        static int Main(string[] args)
        {
            Opcoes o = Opcoes.Ler(args);
            if (o.Console)
            {
                Hospedeiro h = new Hospedeiro(o, null);
                h.Iniciar();
                Console.WriteLine("Vision IA rodando nesta janela. Pressione Enter para parar.");
                Console.ReadLine();
                h.Parar();
                return 0;
            }
            ServiceBase.Run(new Servico(o));
            return 0;
        }
    }

    class Opcoes
    {
        public string Instalacao, Dados, Python, Inicializador, Config, Nome = "Vision IA";
        public bool Console, Central;

        public static Opcoes Ler(string[] args)
        {
            Opcoes o = new Opcoes();
            string exe = System.Reflection.Assembly.GetExecutingAssembly().Location;
            o.Instalacao = Path.GetFullPath(Path.Combine(Path.GetDirectoryName(exe), ".."));
            o.Dados = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Vision IA");
            string dados = null;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--dados" && i + 1 < args.Length) dados = args[++i];
                else if (args[i] == "--console") o.Console = true;
                else if (args[i] == "--central") o.Central = true;
            }
            if (o.Central)
            {
                o.Nome = "Vision IA Central";
                o.Dados = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Vision IA Central");
            }
            if (dados != null) o.Dados = dados;
            o.Python = Path.Combine(o.Instalacao, "python", "python.exe");
            o.Inicializador = Path.Combine(o.Instalacao, o.Central ? Path.Combine("central", "__main__.py") : "vision_ia.py");
            o.Config = Path.Combine(o.Dados, o.Central ? "central.env" : "vision-ia.env");
            return o;
        }
    }

    class Servico : ServiceBase
    {
        readonly Hospedeiro hospedeiro;

        public Servico(Opcoes o)
        {
            ServiceName = o.Nome;
            CanStop = true;
            CanShutdown = true;
            CanPauseAndContinue = false;
            AutoLog = true;
            hospedeiro = new Hospedeiro(o, this);
        }

        protected override void OnStart(string[] args) { hospedeiro.Iniciar(); }

        protected override void OnStop()
        {
            RequestAdditionalTime(60000);
            hospedeiro.Parar();
        }

        protected override void OnShutdown()
        {
            RequestAdditionalTime(60000);
            hospedeiro.Parar();
        }

        public void Evento(string msg, EventLogEntryType tipo)
        {
            try { EventLog.WriteEntry(msg, tipo); } catch { /* origem ainda não registrada: fica só no arquivo */ }
        }
    }

    class Hospedeiro
    {
        const int GraceSeconds = 300;        // tempo de carga antes de começar a vigiar as respostas
        const int CheckEvery = 20;           // segundos entre as perguntas ao servidor
        const int FailuresToRestart = 6;     // 6 x 20 s = 2 minutos sem resposta
        const int StopTimeout = 45;

        readonly Opcoes o;
        readonly Servico servico;
        readonly ManualResetEvent parar = new ManualResetEvent(false);
        readonly object trava = new object();
        Thread laco;
        Process proc;
        Job job;
        DateTime iniciadoEm = DateTime.Now, processoDesde;
        int reinicios, falhasSeguidas, semResposta;
        string ultimoMotivo = "", situacao = "iniciando";
        DateTime? ultimaResposta;
        int porta = 8080;
        bool https;

        public Hospedeiro(Opcoes o, Servico s) { this.o = o; servico = s; }

        string ArquivoParar { get { return Path.Combine(o.Dados, "parar.solicitado"); } }

        public void Iniciar()
        {
            Directory.CreateDirectory(Path.Combine(o.Dados, "logs"));
            try { File.Delete(ArquivoParar); } catch { }
            LerConfig();
            Log(string.Format("serviço iniciado (instalação {0}, dados {1}, porta {2}{3})", o.Instalacao, o.Dados, porta, https ? ", HTTPS" : ""));
            laco = new Thread(Laco) { IsBackground = true, Name = "vision-ia" };
            laco.Start();
        }

        public void Parar()
        {
            Log("parada pedida pelo Windows; avisando o servidor");
            situacao = "parando";
            parar.Set();
            try { File.WriteAllText(ArquivoParar, DateTime.Now.ToString("s")); } catch (Exception e) { Log("arquivo de parada: " + e.Message); }
            Process p = proc;
            bool fechou = p == null || EsperarSair(p, StopTimeout);
            if (!fechou) Log("o servidor não fechou em " + StopTimeout + " s; encerrando à força");
            Encerrar();
            if (laco != null) laco.Join(5000);
            try { File.Delete(ArquivoParar); } catch { }
            situacao = "parado";
            Salvar();
            Log(fechou ? "serviço parado (servidor fechou normalmente)" : "serviço parado");
        }

        static bool EsperarSair(Process p, int segundos)
        {
            try { return p.WaitForExit(segundos * 1000); } catch { return true; }
        }

        void Encerrar()
        {
            lock (trava)
            {
                if (job != null) { job.Encerrar(); job.Dispose(); job = null; }
                if (proc != null) { try { if (!proc.HasExited) proc.Kill(); } catch { } proc.Dispose(); proc = null; }
            }
        }

        void Laco()
        {
            while (!parar.WaitOne(0))
            {
                if (!IniciarSupervisor())
                {
                    situacao = "falhou";
                    if (parar.WaitOne(Espera() * 1000)) break;
                    continue;
                }
                string motivo = Vigiar();
                if (parar.WaitOne(0)) break;
                reinicios++;
                ultimoMotivo = motivo;
                Log("reiniciando: " + motivo);
                if (servico != null) servico.Evento("Vision IA reiniciado: " + motivo, EventLogEntryType.Warning);
                Encerrar();
                situacao = "reiniciando";
                Salvar();
                if (parar.WaitOne(Espera() * 1000)) break;
            }
        }

        int Espera()
        {
            // Rodou bem por 10 minutos: a próxima falha volta a esperar pouco
            if ((DateTime.Now - processoDesde).TotalMinutes > 10) falhasSeguidas = 0;
            int s = Math.Min(5 * (1 << Math.Min(falhasSeguidas, 5)), 120);
            falhasSeguidas++;
            return s;
        }

        bool IniciarSupervisor()
        {
            foreach (string f in new[] { o.Python, o.Inicializador, o.Config })
                if (!File.Exists(f)) { Log("ERRO: arquivo não encontrado: " + f); ultimoMotivo = "arquivo não encontrado: " + f; return false; }
            try
            {
                ProcessStartInfo si = o.Central
                    ? new ProcessStartInfo(o.Python, "-m central")
                    : new ProcessStartInfo(o.Python, string.Format("\"{0}\" --config \"{1}\"", o.Inicializador, o.Config));
                si.WorkingDirectory = o.Instalacao;
                si.UseShellExecute = false;
                si.CreateNoWindow = true;
                si.EnvironmentVariables["VISIONIA_ARQUIVO_PARAR"] = ArquivoParar;
                si.EnvironmentVariables["VISIONIA_SERVICO"] = "1";
                if (o.Central)
                {
                    si.EnvironmentVariables["VISIONIA_CENTRAL_DIR"] = o.Dados;
                    si.EnvironmentVariables["VISIONIA_CENTRAL_CONFIG"] = o.Config;
                }
                lock (trava)
                {
                    job = new Job();
                    proc = Process.Start(si);
                    job.Adicionar(proc);
                }
                processoDesde = DateTime.Now;
                semResposta = 0;
                situacao = "rodando";
                Log("supervisor iniciado (pid " + proc.Id + ")");
                Salvar();
                return true;
            }
            catch (Exception e)
            {
                Log("ERRO ao iniciar o supervisor: " + e.Message);
                ultimoMotivo = "falha ao iniciar: " + e.Message;
                Encerrar();
                return false;
            }
        }

        // Fica aqui enquanto está tudo bem. Devolve o motivo do reinício.
        string Vigiar()
        {
            Process p = proc;
            DateTime proxima = DateTime.Now.AddSeconds(CheckEvery);
            while (!parar.WaitOne(1000))
            {
                if (p.HasExited)
                {
                    int code = p.ExitCode;
                    if (code == 0) return "o supervisor encerrou (código 0)";
                    return "o supervisor terminou com o código " + code;
                }
                if (DateTime.Now < proxima) continue;
                proxima = DateTime.Now.AddSeconds(CheckEvery);
                bool ok = Responde();
                if (ok) { semResposta = 0; ultimaResposta = DateTime.Now; situacao = "rodando"; }
                else if ((DateTime.Now - processoDesde).TotalSeconds > GraceSeconds)
                {
                    semResposta++;
                    situacao = "sem resposta (" + semResposta + ")";
                    Log("o servidor não respondeu (" + semResposta + " de " + FailuresToRestart + ")");
                    if (semResposta >= FailuresToRestart)
                        return "o servidor parou de responder por " + (FailuresToRestart * CheckEvery) + " s";
                }
                Salvar();
            }
            return "parada";
        }

        bool Responde()
        {
            try
            {
                string url = o.Central
                    ? string.Format("https://127.0.0.1:{0}/api/saude", porta)
                    : string.Format("{0}://127.0.0.1:{1}/api/info", https ? "https" : "http", porta);
                HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
                r.Timeout = 10000;
                r.ReadWriteTimeout = 10000;
                r.Proxy = null;
                // Só a verificação local: o certificado do próprio servidor pode ser autoassinado
                r.ServerCertificateValidationCallback = delegate { return true; };
                using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
                    return (int)resp.StatusCode == 200;
            }
            catch { return false; }
        }

        void LerConfig()
        {
            if (o.Central) { porta = 37500; https = true; }
            try
            {
                foreach (string linha in File.ReadAllLines(o.Config))
                {
                    string l = linha.Trim();
                    if (!o.Central && l.StartsWith("VMS_PORT=")) int.TryParse(l.Substring(9).Trim(), out porta);
                    if (o.Central && l.StartsWith("VISIONIA_CENTRAL_PORTA=")) int.TryParse(l.Substring(23).Trim(), out porta);
                    if (!o.Central && l.StartsWith("VMS_HTTPS="))
                    {
                        string v = l.Substring(10).Trim().ToLowerInvariant();
                        https = v == "1" || v == "true" || v == "sim" || v == "yes";
                    }
                }
            }
            catch (Exception e) { Log("configuração: " + e.Message); }
        }

        static string Json(string s)
        {
            return "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", " ").Replace("\n", " ") + "\"";
        }

        static long Unix(DateTime t) { return (long)(t.ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }

        void Salvar()
        {
            try
            {
                Process p = proc;
                string json = "{" +
                    "\"servico\": " + Json(o.Nome) + ", \"situacao\": " + Json(situacao) +
                    ", \"pid_servico\": " + Process.GetCurrentProcess().Id +
                    ", \"pid_supervisor\": " + (p != null ? p.Id.ToString() : "null") +
                    ", \"iniciado_em\": " + Unix(iniciadoEm) +
                    ", \"reinicios\": " + reinicios +
                    ", \"ultimo_motivo\": " + Json(ultimoMotivo) +
                    ", \"ultima_resposta\": " + (ultimaResposta.HasValue ? Unix(ultimaResposta.Value).ToString() : "null") +
                    ", \"atualizado_em\": " + Unix(DateTime.Now) + "}";
                string tmp = Path.Combine(o.Dados, "servico-estado.tmp");
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                string dst = Path.Combine(o.Dados, "servico-estado.json");
                if (File.Exists(dst)) File.Replace(tmp, dst, null); else File.Move(tmp, dst);
            }
            catch { }
        }

        readonly object logTrava = new object();

        void Log(string msg)
        {
            lock (logTrava)
            {
                try
                {
                    string f = Path.Combine(o.Dados, "logs", "servico.log");
                    FileInfo fi = new FileInfo(f);
                    if (fi.Exists && fi.Length > 5 * 1024 * 1024)
                    {
                        string old = f + ".1";
                        if (File.Exists(old)) File.Delete(old);
                        File.Move(f, old);
                    }
                    File.AppendAllText(f, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + msg + Environment.NewLine, new UTF8Encoding(false));
                }
                catch { }
                if (o.Console) Console.WriteLine(msg);
            }
        }
    }

    // Job do Windows: os processos filhos são encerrados junto (inclusive os netos: FFmpeg, processo de IA)
    sealed class Job : IDisposable
    {
        IntPtr handle;

        public Job()
        {
            handle = CreateJobObject(IntPtr.Zero, null);
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            int len = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr ptr = Marshal.AllocHGlobal(len);
            try
            {
                Marshal.StructureToPtr(info, ptr, false);
                SetInformationJobObject(handle, 9 /* JobObjectExtendedLimitInformation */, ptr, (uint)len);
            }
            finally { Marshal.FreeHGlobal(ptr); }
        }

        public void Adicionar(Process p) { AssignProcessToJobObject(handle, p.Handle); }

        public void Encerrar() { if (handle != IntPtr.Zero) TerminateJobObject(handle, 1); }

        public void Dispose()
        {
            if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
        }

        [StructLayout(LayoutKind.Sequential)]
        struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct IO_COUNTERS
        {
            public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount;
            public ulong ReadTransferCount, WriteTransferCount, OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr CreateJobObject(IntPtr attrs, string name);

        [DllImport("kernel32.dll")]
        static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint len);

        [DllImport("kernel32.dll")]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll")]
        static extern bool TerminateJobObject(IntPtr job, uint exitCode);

        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr h);
    }
}
