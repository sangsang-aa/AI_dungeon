using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace EtgGym
{
    // ADR-221: static room terrain. Pure filtering, formatting and per-room cache.
    // The engine read lives in TerrainProbeEngine so this file compiles against test stubs.
    internal static class TerrainProbe
    {
        internal const int Margin = 2;
        internal const string LayerName = "Collision Layer";
        private static object _room;
        private static IntVector2 _base;
        private static IntVector2 _dims;
        private static readonly List<Vector4> Boxes = new List<Vector4>();
        private static readonly List<IntVector2> Pits = new List<IntVector2>();
        private static bool _failed;

        private static string F(float v)
        {
            if (float.IsNaN(v) || float.IsInfinity(v)) throw new ArgumentException("invalid terrain coordinate");
            return v.ToString("R", CultureInfo.InvariantCulture);
        }

        // Only boxes the player's own colliders can hit. Enemy-only and bullet-only boxes are not walls for the player.
        internal static bool Blocks(PixelCollider box)
        {
            return box.Enabled && !box.IsTrigger && box.UnitDimensions.x > 0f && box.UnitDimensions.y > 0f
                && (box.CanCollideWith(CollisionLayer.PlayerCollider) || box.CanCollideWith(CollisionLayer.PlayerHitBox));
        }

        internal static void Append(StringBuilder sb, IList<Vector4> boxes, IList<IntVector2> pits)
        {
            sb.Append(",\"wall_boxes\":[");
            for (int i = 0; i < boxes.Count; ++i)
            {
                Vector4 b = boxes[i];
                if (i != 0) sb.Append(',');
                sb.Append('[').Append(F(b.x)).Append(',').Append(F(b.y)).Append(',')
                  .Append(F(b.z)).Append(',').Append(F(b.w)).Append(']');
            }
            sb.Append("],\"pits\":[");
            for (int i = 0; i < pits.Count; ++i)
            {
                if (i != 0) sb.Append(',');
                sb.Append('[').Append(pits[i].x).Append(',').Append(pits[i].y).Append(']');
            }
            sb.Append(']');
        }

        private static void Null(ref int mark, StringBuilder sb)
        {
            sb.Length = mark;
            sb.Append(",\"wall_boxes\":null,\"pits\":null");
        }

        internal static void AppendCurrent(StringBuilder sb, object room, IntVector2 basePos, IntVector2 dims)
        {
            int mark = sb.Length;
            if (room == null) { Null(ref mark, sb); return; }
            if (!ReferenceEquals(room, _room) || _base != basePos || _dims != dims)
            {
                _room = room;
                _base = basePos;
                _dims = dims;
                Boxes.Clear();
                Pits.Clear();
                _failed = false;
                try
                {
                    TerrainProbeEngine.Collect(room, basePos, dims, Boxes, Pits);
                }
                catch (Exception)
                {
                    // A failed optional read must not corrupt the enclosing observation or imply safety.
                    Boxes.Clear();
                    Pits.Clear();
                    _failed = true;
                }
            }
            if (_failed) { Null(ref mark, sb); return; }
            try
            {
                Append(sb, Boxes, Pits);
            }
            catch (Exception)
            {
                Null(ref mark, sb);
            }
        }
    }
}
