using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using BepInEx.Logging;

namespace EtgGym.Net
{
    public struct TcpAction
    {
        public int Move;
        public int Aim;
        public int Shoot;
        public int Roll;
        public int Reload;
        public int Interact;
        public int Reset;
        public bool SingleShot;
        public bool FireCourse;
        public bool Wall;
        public bool FireWall;
        // ADR-065: opt-in human teleop negotiation. 0 (default) keeps the exact
        // training/eval injection path; 1 switches the plugin to read the real
        // in-game input and publish it as additive obs fields without injecting.
        public int Human;
        // ADR-070: hybrid takeover, only meaningful together with Human=1.
        // 1 = policy drives unless the human is pressing a move key; the human
        // input then overrides per frame and policy resumes on release.
        public int Takeover;
        // ADR-136: per-reset roster override. -1 keeps the startup config;
        // 0 = three Bullet Kin; 1 = 3 Kin + 1 Red; 2 = 2 Kin + 2 Red; 3 = 2 Red only.
        public int RedShotgun;
        public int RedLayout;
        public bool RedTrap;
        public int TrapSides;
        public bool AttackProbe;
        public bool DamageProbe;
        public bool BodyProbe;
        // ADR-221: opt-in static terrain (engine wall boxes and pit cells) in the room observation.
        public bool TerrainProbe;
        public bool MixedEval;
        public int MixedExtra;
        public bool ShotProbe;
        public bool ShotVelocityV1;
        public int Seq;
        public long ClientTimeMs;
        public long RecvTicks;
        public double ParseMs;
    }

    /// <summary>
    /// Minimal newline-delimited JSON TCP server for the local Python client.
    /// Networking runs on background threads; Unity reads/writes via the public methods.
    /// </summary>
    public sealed class TcpServer
    {
        public const int DefaultPort = 8765;

        private readonly int _port;
        private readonly object _actionLock = new object();
        private TcpListener _listener;
        private Thread _listenThread;
        private volatile bool _running;
        private ClientSession _session;
        private TcpAction _action;
        private bool _hasAction;

        public TcpServer(int port)
        {
            _port = port;
        }

        public bool HasClient
        {
            get
            {
                ClientSession session = _session;
                return session != null && session.Active;
            }
        }

        public void Start()
        {
            if (_running) return;
            _running = true;
            _listenThread = new Thread(ListenLoop);
            _listenThread.IsBackground = true;
            _listenThread.Name = "EtgGym-TcpListen";
            _listenThread.Start();
            Log("[S1-C] TCP server starting on 127.0.0.1:" + _port);
        }

        public void Stop()
        {
            _running = false;
            try
            {
                if (_listener != null) _listener.Stop();
            }
            catch
            {
            }

            ClientSession session = _session;
            if (session != null) session.Stop();
            _session = null;
        }

        public void PublishObservation(string json)
        {
            ClientSession session = _session;
            if (session != null) session.Enqueue(json);
        }

        public bool TryGetAction(out TcpAction action)
        {
            lock (_actionLock)
            {
                action = _action;
                return _hasAction;
            }
        }

        private void ListenLoop()
        {
            try
            {
                _listener = new TcpListener(IPAddress.Loopback, _port);
                _listener.Start();
                Log("[S1-C] TCP listening on 127.0.0.1:" + _port);
                while (_running)
                {
                    TcpClient client = _listener.AcceptTcpClient();
                    client.NoDelay = true;

                    ClientSession old = _session;
                    if (old != null) old.Stop();

                    ClientSession session = new ClientSession(client, this);
                    _session = session;
                    session.Start();
                    Log("[S1-C] TCP client connected");
                }
            }
            catch (Exception ex)
            {
                if (_running) Log("[S1-C] TCP listener stopped: " + ex.Message);
            }
        }

        internal void OnActionLine(string line)
        {
            if (string.IsNullOrEmpty(line)) return;
            long parseStartTicks = DateTime.UtcNow.Ticks;

            TcpAction action = new TcpAction();
            action.Move = Clamp(JsonInt(line, "move", 0), 0, 8);
            action.Aim = Clamp(JsonInt(line, "aim", 0), 0, 15);
            action.Shoot = Clamp(JsonInt(line, "shoot", 0), 0, 1);
            action.Roll = Clamp(JsonInt(line, "roll", 0), 0, 1);
            action.Reload = Clamp(JsonInt(line, "reload", 0), 0, 1);
            action.Interact = Clamp(JsonInt(line, "interact", 0), 0, 1);
            action.Reset = Clamp(JsonInt(line, "reset", 0), 0, 1);
            action.ShotProbe = action.Reset == 1 && JsonInt(line, "shot_probe", 0) == 1;
            action.ShotVelocityV1 = action.Reset == 1 && JsonInt(line, "shot_velocity", 0) == 1;
            action.Human = Clamp(JsonInt(line, "human", 0), 0, 1); // ADR-065
            action.Takeover = Clamp(JsonInt(line, "takeover", 0), 0, 1); // ADR-070
            action.RedShotgun = Clamp(JsonInt(line, "red_shotgun", -1), -1, 3); // ADR-136/137/139 roster
            action.SingleShot = action.Reset == 1 && action.RedShotgun == -1
                && action.Human == 0 && action.Takeover == 0 && action.ShotVelocityV1
                && JsonInt(line, "single_shot", 0) == 1;
            action.FireCourse = action.Reset == 0 && action.Human == 0 && action.Takeover == 0
                && JsonInt(line, "course_fire", 0) == 1;
            action.Seq = JsonInt(line, "seq", 0);
            action.RedTrap = line.IndexOf("\"red_trap\"", StringComparison.Ordinal) >= 0;
            action.AttackProbe = line.IndexOf("\"attack_probe\"", StringComparison.Ordinal) >= 0;
            action.MixedEval = line.IndexOf("\"mixed_eval\"", StringComparison.Ordinal) >= 0;
            action.DamageProbe = line.IndexOf("\"damage_probe\"", StringComparison.Ordinal) >= 0;
            action.BodyProbe = line.IndexOf("\"body_probe\"", StringComparison.Ordinal) >= 0;
            action.TerrainProbe = line.IndexOf("\"terrain_probe\"", StringComparison.Ordinal) >= 0;
            if (action.TerrainProbe && action.Reset != 1) return;
            if (line.IndexOf("\"mixed_extra\"", StringComparison.Ordinal) >= 0)
            {
                action.MixedExtra = JsonInt(line, "mixed_extra", 0);
                if (!action.MixedEval || !action.BodyProbe || !action.RedTrap ||
                    !ValidExtras(JsonInt(line, "red_layout", 0), action.MixedExtra)) return;
            }
            if (action.BodyProbe && (action.Reset != 1 ||
                (line.IndexOf("\"red_layout\"", StringComparison.Ordinal) < 0 &&
                 !ValidWallCommand(line, action)))) return;
            if (action.DamageProbe && (!action.AttackProbe
                || JsonInt(line, "red_layout", 0) < 10000 || (action.RedTrap && JsonInt(line, "red_trap", 0) == 1))) return;
            // Mixed diagnostics require both probes. Legacy mixed evaluation still requires a wave plan.
            if (action.MixedEval && (!action.AttackProbe || action.BodyProbe != action.DamageProbe
                || (!action.BodyProbe && !action.RedTrap))) return;
            if (action.AttackProbe && line.IndexOf("\"red_layout\"", StringComparison.Ordinal) < 0) return;
            if (action.RedTrap && JsonInt(line, "red_layout", 0) < 10000) return;
            if (action.RedTrap)
            {
                int code = JsonInt(line, "red_trap", 0);
                if (code != 1)
                {
                    string digits = code.ToString(CultureInfo.InvariantCulture);
                    if (digits.Length != 6) return;
                    int mask = 0;
                    foreach (char digit in digits)
                    {
                        if (digit < '1' || digit > '4') return;
                        mask |= 1 << (digit - '1');
                    }
                    if (mask != 15) return;
                    action.TrapSides = code;
                }
            }
            if (line.IndexOf("\"red_layout\"", StringComparison.Ordinal) >= 0)
            {
                action.RedLayout = JsonInt(line, "red_layout", 0);
                if (action.RedLayout <= 0 || action.Reset != 1 || action.RedShotgun != 3
                    || !action.ShotVelocityV1 || !ValidWallCommand(line, action, true)) return;
            }
            if (line.IndexOf("\"wall_row\"", StringComparison.Ordinal) >= 0
                || line.IndexOf("\"wall_fire\"", StringComparison.Ordinal) >= 0)
            {
                // Reject mixed requests before publishing an action or changing the roster.
                bool reset = action.Reset == 1;
                if (!ValidWallCommand(line, action)) return;
                action.Wall = reset;
                action.FireWall = !reset;
            }
            action.ClientTimeMs = JsonLong(line, "client_time", 0);
            action.ParseMs = (DateTime.UtcNow.Ticks - parseStartTicks) / 10000.0;
            action.RecvTicks = DateTime.UtcNow.Ticks;

            lock (_actionLock)
            {
                _action = action;
                _hasAction = true;
            }
        }

        // One or two 3-digit groups: type (1..3) followed by spawn site (01..12).
        private static bool ValidExtras(int layout, int extra)
        {
            if (layout < 10000 || layout > 121212 || extra < 101 || extra > 312312) return false;
            int mask = 0;
            for (int i = 0; i < 3; ++i)
            {
                int s = layout % 100;
                if (s < 1 || s > 12 || (mask & (1 << s)) != 0) return false;
                mask |= 1 << s;
                layout /= 100;
            }
            while (extra > 0)
            {
                int kind = (extra % 1000) / 100, s = extra % 100;
                if (kind < 1 || kind > 3 || s < 1 || s > 12 || (mask & (1 << s)) != 0) return false;
                mask |= 1 << s;
                extra /= 1000;
            }
            return true;
        }

        // CourseClient emits a flat integer object. Reject mixed or malformed commands
        // before the legacy parser's clamping can turn them into valid actions.
        private static bool ValidWallCommand(string line, TcpAction action, bool layout = false)
        {
            string body = line.Trim();
            if (body[0] != '{' || body[body.Length-1] != '}' || action.Seq <= 0) return false;
            var seen = new HashSet<string>();
            foreach (string field in body.Substring(1, body.Length-2).Split(','))
            {
                string[] pair = field.Split(':');
                if (pair.Length != 2) return false;
                string key = pair[0].Trim(), value = pair[1].Trim();
                if (!seen.Add(key)) return false;
                switch (key)
                {
                    case "\"seq\"":
                        if (value != action.Seq.ToString(CultureInfo.InvariantCulture)) return false;
                        break;
                    case "\"client_time\"":
                        long ms;
                        if (!long.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out ms))
                            return false;
                        break;
                    case "\"move\"": case "\"aim\"": case "\"shoot\"": case "\"roll\"":
                    case "\"reload\"": case "\"interact\"":
                        if (value != "0") return false;
                        break;
                    case "\"reset\"":
                        if (value != (action.Reset == 1 ? "1" : "0")) return false;
                        break;
                    case "\"body_probe\"":
                        if (!action.BodyProbe || action.Reset != 1 || value != "1") return false;
                        break;
                    case "\"terrain_probe\"":
                        if (!action.TerrainProbe || action.Reset != 1 || value != "1") return false;
                        break;
                    case "\"red_layout\"":
                        if (!layout || value != action.RedLayout.ToString(CultureInfo.InvariantCulture)) return false;
                        break;
                    case "\"red_trap\"":
                        if (!layout || action.RedLayout < 10000 ||
                            value != (action.TrapSides == 0 ? "1" : action.TrapSides.ToString(CultureInfo.InvariantCulture))) return false;
                        break;
                    case "\"attack_probe\"":
                    case "\"damage_probe\"":
                        if (!layout || value != "1") return false;
                        break;
                    case "\"mixed_extra\"":
                        if (!layout || !action.MixedEval || action.MixedExtra == 0 ||
                            value != action.MixedExtra.ToString(CultureInfo.InvariantCulture)) return false;
                        break;
                    case "\"mixed_eval\"":
                        if (!layout || value != "1" || (action.RedTrap && action.TrapSides == 0) ||
                            action.RedLayout < 10000 || !action.AttackProbe) return false;
                        break;
                    case "\"red_shotgun\"":
                        if (action.BodyProbe && !layout)
                        {
                            if (value.Length != 1 || value[0] < '0' || value[0] > '3') return false;
                        }
                        else if (!layout || value != "3") return false;
                        break;
                    case "\"wall_row\"": case "\"shot_probe\"":
                        if (layout || action.BodyProbe || action.Reset != 1 || value != "1") return false;
                        break;
                    case "\"shot_velocity\"":
                        if (action.Reset != 1 || value != "1") return false;
                        break;
                    case "\"wall_fire\"":
                        if (action.Reset != 0 || value != "1") return false;
                        break;
                    default: return false;
                }
            }
            if (action.BodyProbe && !layout) return seen.Contains("\"reset\"") && seen.Contains("\"body_probe\"");
            if (layout) return seen.Contains("\"red_layout\"") && seen.Contains("\"red_shotgun\"")
                && seen.Contains("\"reset\"") && seen.Contains("\"shot_velocity\"");
            return action.Reset == 0 || (action.ShotProbe && action.ShotVelocityV1);
        }

        private void OnClientClosed(ClientSession session)
        {
            if (_session == session) _session = null;
            lock (_actionLock)
            {
                _hasAction = false;
            }
            Log("[S1-C] TCP client disconnected");
        }

        private static int Clamp(int value, int min, int max)
        {
            if (value < min) return min;
            if (value > max) return max;
            return value;
        }

        private static int JsonInt(string json, string key, int defaultValue)
        {
            long value = JsonLong(json, key, defaultValue);
            if (value < int.MinValue) return int.MinValue;
            if (value > int.MaxValue) return int.MaxValue;
            return (int)value;
        }

        private static long JsonLong(string json, string key, long defaultValue)
        {
            string token = "\"" + key + "\"";
            int index = json.IndexOf(token, StringComparison.Ordinal);
            if (index < 0) return defaultValue;
            int colon = json.IndexOf(':', index + token.Length);
            if (colon < 0) return defaultValue;

            int start = colon + 1;
            while (start < json.Length && (char.IsWhiteSpace(json[start]) || json[start] == '"')) start++;
            int end = start;
            while (end < json.Length && (char.IsDigit(json[end]) || json[end] == '-' || json[end] == '+')) end++;
            if (end <= start) return defaultValue;

            long value;
            if (long.TryParse(json.Substring(start, end - start), NumberStyles.Integer, CultureInfo.InvariantCulture, out value))
            {
                return value;
            }
            return defaultValue;
        }

        private static void Log(string message)
        {
            ManualLogSource log = EtgGymPlugin.LogSource;
            if (log != null) log.LogInfo(message);
        }

        private sealed class ClientSession
        {
            private readonly TcpClient _client;
            private readonly NetworkStream _stream;
            private readonly TcpServer _server;
            private readonly object _sendLock = new object();
            private readonly Queue<string> _sendQueue = new Queue<string>();
            private readonly AutoResetEvent _sendSignal = new AutoResetEvent(false);
            private Thread _readerThread;
            private Thread _writerThread;
            private volatile bool _active;

            public ClientSession(TcpClient client, TcpServer server)
            {
                _client = client;
                _stream = client.GetStream();
                _server = server;
            }

            public bool Active
            {
                get { return _active; }
            }

            public void Start()
            {
                _active = true;
                _readerThread = new Thread(ReadLoop);
                _readerThread.IsBackground = true;
                _readerThread.Name = "EtgGym-TcpRead";
                _readerThread.Start();

                _writerThread = new Thread(WriteLoop);
                _writerThread.IsBackground = true;
                _writerThread.Name = "EtgGym-TcpWrite";
                _writerThread.Start();
            }

            public void Enqueue(string json)
            {
                if (!_active) return;
                lock (_sendLock)
                {
                    // Drop old observations if the client is slow; keep the latest.
                    while (_sendQueue.Count >= 120) _sendQueue.Dequeue();
                    _sendQueue.Enqueue(json);
                }
                _sendSignal.Set();
            }

            public void Stop()
            {
                if (!_active) return;
                _active = false;
                try { _sendSignal.Set(); } catch { }
                try { _client.Close(); } catch { }
                _server.OnClientClosed(this);
            }

            private void ReadLoop()
            {
                try
                {
                    using (StreamReader reader = new StreamReader(_stream, Encoding.UTF8))
                    {
                        string line;
                        while (_active && (line = reader.ReadLine()) != null)
                        {
                            _server.OnActionLine(line);
                        }
                    }
                }
                catch
                {
                }
                finally
                {
                    Stop();
                }
            }

            private void WriteLoop()
            {
                try
                {
                    while (_active)
                    {
                        _sendSignal.WaitOne(100);
                        while (_active)
                        {
                            string message = null;
                            lock (_sendLock)
                            {
                                if (_sendQueue.Count > 0) message = _sendQueue.Dequeue();
                            }
                            if (message == null) break;

                            byte[] bytes = Encoding.UTF8.GetBytes(message + "\n");
                            _stream.Write(bytes, 0, bytes.Length);
                            _stream.Flush();
                        }
                    }
                }
                catch
                {
                }
                finally
                {
                    Stop();
                }
            }
        }
    }
}
