// Run in a separate CLR process, without the game or a TCP connection.
// Stubs replace the engine types; TerrainProbeEngine is replaced by a scripted collector.
using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace UnityEngine
{
    public struct Vector2 { public float x, y; public Vector2(float u, float v) { x = u; y = v; } }
    public struct Vector4 { public float x, y, z, w; public Vector4(float a, float b, float c, float d) { x = a; y = b; z = c; w = d; } }
}

namespace EtgGym
{
    public enum CollisionLayer { PlayerHitBox = 0, PlayerCollider = 1, EnemyHitBox = 2, EnemyCollider = 3, HighObstacle = 10, EnemyBlocker = 11 }
    public struct IntVector2
    {
        public int x, y;
        public IntVector2(int a, int b) { x = a; y = b; }
        public static bool operator ==(IntVector2 a, IntVector2 b) { return a.x == b.x && a.y == b.y; }
        public static bool operator !=(IntVector2 a, IntVector2 b) { return !(a == b); }
        public override bool Equals(object o) { return o is IntVector2 && (IntVector2)o == this; }
        public override int GetHashCode() { return x * 31 + y; }
    }
    internal class PixelCollider
    {
        public CollisionLayer CollisionLayer;
        public bool Enabled = true, IsTrigger = false, HitsPlayer = true;
        public Vector2 UnitBottomLeft = new Vector2(0f, 0f);
        public Vector2 Size = new Vector2(1f, 1f);
        public Vector2 UnitDimensions { get { return Size; } }
        public bool CanCollideWith(CollisionLayer layer) { return HitsPlayer && (layer == CollisionLayer.PlayerCollider || layer == CollisionLayer.PlayerHitBox); }
    }
    internal static class TerrainProbeEngine
    {
        internal static int Calls;
        internal static bool Throw;
        internal static List<Vector4> Boxes = new List<Vector4>();
        internal static List<IntVector2> Pits = new List<IntVector2>();
        internal static void Collect(object room, IntVector2 basePos, IntVector2 dims, List<Vector4> boxes, List<IntVector2> pits)
        {
            Calls++;
            if (Throw) throw new InvalidOperationException("scripted failure");
            boxes.AddRange(Boxes);
            pits.AddRange(Pits);
        }
    }

    public static class TerrainProbeTests
    {
        private static string Room(object room, int bx, int by, int dx, int dy)
        {
            var sb = new StringBuilder("{\"room\":{\"walls\":[]");
            TerrainProbe.AppendCurrent(sb, room, new IntVector2(bx, by), new IntVector2(dx, dy));
            return sb.Append("}}").ToString();
        }

        private static string Expect(bool ok, string name)
        {
            if (!ok) throw new Exception("TerrainProbeTests failed: " + name);
            return "{\"ok\":true,\"case\":\"" + name + "\"}";
        }

        public static void Run()
        {
            var lines = new List<string>();
            var a = new object(); var b = new object();
            TerrainProbeEngine.Boxes = new List<Vector4> { new Vector4(1.088f, 1.775f, 17.825f, 0.25f) };
            TerrainProbeEngine.Pits = new List<IntVector2> { new IntVector2(3, 4) };
            string s = Room(a, 0, 0, 20, 20);
            lines.Add(Expect(s == "{\"room\":{\"walls\":[],\"wall_boxes\":[[1.088,1.775,17.825,0.25]],\"pits\":[[3,4]]}}", "format"));
            int calls = TerrainProbeEngine.Calls;
            Room(a, 0, 0, 20, 20);
            lines.Add(Expect(TerrainProbeEngine.Calls == calls, "cache same room"));
            Room(a, 5, 0, 20, 20);
            lines.Add(Expect(TerrainProbeEngine.Calls == calls + 1, "cache new base"));
            Room(b, 0, 0, 20, 20);
            lines.Add(Expect(TerrainProbeEngine.Calls == calls + 2, "cache new room"));
            lines.Add(Expect(Room(null, 0, 0, 20, 20).Contains("\"wall_boxes\":null,\"pits\":null"), "null room"));
            TerrainProbeEngine.Throw = true;
            Room(new object(), 0, 0, 20, 20);
            lines.Add(Expect(Room(new object(), 0, 0, 20, 20).EndsWith("\"wall_boxes\":null,\"pits\":null}}"), "engine failure"));
            TerrainProbeEngine.Throw = false;
            lines.Add(Expect(Room(new object(), 0, 0, 20, 20).Contains("\"wall_boxes\":[["), "recovers for next room"));
            lines.Add(Expect(!TerrainProbe.Blocks(new PixelCollider { Enabled = false }), "disabled box"));
            lines.Add(Expect(!TerrainProbe.Blocks(new PixelCollider { IsTrigger = true }), "trigger box"));
            lines.Add(Expect(!TerrainProbe.Blocks(new PixelCollider { HitsPlayer = false, CollisionLayer = CollisionLayer.EnemyBlocker }), "enemy only box"));
            lines.Add(Expect(!TerrainProbe.Blocks(new PixelCollider { Size = new Vector2(0f, 1f) }), "empty box"));
            lines.Add(Expect(TerrainProbe.Blocks(new PixelCollider { CollisionLayer = CollisionLayer.HighObstacle }), "wall box"));
            foreach (string line in lines) Console.WriteLine(line);
        }
    }
}
