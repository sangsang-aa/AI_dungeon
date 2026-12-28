using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using HarmonyLib;
using UnityEngine;

namespace EtgGym
{
    // ADR-203. Only observes the primary player. Nothing here changes game arguments or results.
    internal static class DamageProbe
    {
        internal static int ActionSeq;
        private static PlayerController player;
        private static HealthHaver health;
        private static int episode, reset, call, generation, playerId;
        private static float lastHp;
        private static string error;
        private static bool installed, attempted, recordCenters;
        private static readonly Dictionary<int, int> generations = new Dictionary<int, int>();
        private static readonly List<Row> rows = new List<Row>();
        private static readonly List<string> visible = new List<string>();
        private static Scope top;
        private static bool Active { get { return !ReferenceEquals(player, null) && error == null; } }

        internal sealed class Row
        {
            internal int Call;
            internal string Fields;
        }

        // Harmony stores a separate __state per invocation, including nested callbacks.
        internal sealed class Scope
        {
            internal Scope Parent;
            internal Row Caller;
            internal Projectile Shot;
            internal string Geometry;
            internal int Call;
            internal float Hp, Armor;
        }

        internal static void Begin(PlayerController target, int seq, bool centers = false)
        {
            End();
            recordCenters = centers;
            player = target;
            reset = ActionSeq = seq;
            episode++;
            try
            {
                playerId = target.GetInstanceID();
                if (!attempted)
                {
                    attempted = true;
                    var harmony = new Harmony(EtgGymPlugin.Guid + ".damage");
                    foreach (Type patch in new[] { typeof(Apply), typeof(Body), typeof(Impact), typeof(Bullet),
                             typeof(Spawn), typeof(Start), typeof(Despawn), typeof(Destroy) })
                        harmony.PatchAll(patch);
                    installed = true;
                }
                if (!installed) { Fail("hooks"); return; }
                health = player.healthHaver;
                lastHp = health.GetCurrentHealth();
                health.OnDamaged += Damaged;
                health.OnHealthChanged += Changed;
                player.OnHitByProjectile += Hit;
            }
            catch (Exception ex)
            {
                Fail("hooks");
                EtgGymPlugin.LogSource.LogError("[damage] " + ex);
            }
        }

        internal static void End()
        {
            if (!ReferenceEquals(health, null))
            {
                health.OnDamaged -= Damaged;
                health.OnHealthChanged -= Changed;
            }
            if (!ReferenceEquals(player, null)) player.OnHitByProjectile -= Hit;
            player = null;
            recordCenters = false;
            health = null;
            top = null;
            rows.Clear();
            visible.Clear();
            generations.Clear();
            playerId = call = generation = ActionSeq = 0;
            error = null;
        }

        internal static void Fail(string reason)
        {
            if (Active) error = reason; // Sticky until a new reset, never report a gap as an empty window.
        }

        private static string F(float x)
        {
            if (float.IsNaN(x) || float.IsInfinity(x)) { Fail("nonfinite"); return "null"; }
            return x.ToString("R", CultureInfo.InvariantCulture);
        }

        private static string Point(Vector2 p) { return "[" + F(p.x) + "," + F(p.y) + "]"; }
        private static string Box(PixelCollider box)
        {
            return box == null ? "null" : "{\"layer\":" + (int)box.CollisionLayer +
                ",\"min\":" + Point(box.UnitBottomLeft) + ",\"size\":" + Point(box.UnitDimensions) + "}";
        }

        // Our patches run on the source side. Copy values before CollisionData returns to the pool.
        private static string Geometry(CollisionData c)
        {
            return ",\"player_box\":" + Box(c.OtherPixelCollider) + ",\"source_box\":" + Box(c.MyPixelCollider)
                + ",\"contact\":" + Point(c.Contact) + ",\"source_normal\":" + Point(c.Normal);
        }

        private static Row Add(string kind, string fields, int id)
        {
            if (rows.Count >= 256) { Fail("overflow"); return null; }
            var row = new Row { Call = id, Fields = ",\"kind\":\"" + kind + "\",\"action\":" + ActionSeq
                + ",\"rolling\":" + (player.IsDodgeRolling ? "true" : "false")
                + ",\"vulnerable\":" + (health.IsVulnerable && !health.PreventAllDamage ? "true" : "false")
                + ",\"frame\":" + Time.frameCount + ",\"time\":" + F(Time.time) + fields };
            rows.Add(row);
            return row;
        }

        private static string Source(Projectile p)
        {
            int id = p.GetInstanceID(), gen;
            generations.TryGetValue(id, out gen);
            AIActor owner = p.Owner as AIActor;
            bool trap = ProjectileCourse.Owns(p);
            string kind = trap && p.Owner == null ? "trap_bullet" :
                (!trap && owner != null && p.TrapOwner == null ? "enemy_bullet" : "unknown");
            return ",\"source\":{\"kind\":\"" + kind + "\",\"shot\":" + id +
                ",\"generation\":" + gen + (owner == null ? "" : ",\"actor\":" + owner.GetInstanceID()) + "}";
        }

        private static void Lifetime(Projectile p, bool spawn, bool start)
        {
            if (!Active) return;
            try
            {
                int id = p.GetInstanceID();
                // Pool OnSpawned may itself invoke Start. Non-pooled bullets only have Start.
                if (!spawn && !start) generations.Remove(id);
                else if (spawn || !generations.ContainsKey(id)) generations[id] = ++generation;
            }
            catch { Fail("lifetime"); }
        }

        internal static void Visible(Projectile p)
        {
            if (!Active) return;
            try
            {
                int id = p.GetInstanceID(), gen;
                generations.TryGetValue(id, out gen);
                visible.Add("[" + id + "," + gen + "]");
            }
            catch { Fail("visible"); }
        }

        private static Scope Push()
        {
            top = new Scope { Parent = top };
            return top;
        }

        private static void Close(Scope scope, Exception exception)
        {
            if (scope == null) return;
            if (exception != null || top != scope) Fail("scope");
            top = scope.Parent;
        }

        [HarmonyPatch(typeof(AIActor), "OnCollision")]
        private static class Body
        {
            private static void Prefix(AIActor __instance, CollisionData collision, out Scope __state)
            {
                __state = null;
                if (!Active) return;
                try
                {
                    if (collision.collisionType != CollisionData.CollisionType.Rigidbody ||
                        collision.OtherRigidbody != player.specRigidbody) return;
                    __state = Push();
                    top.Caller = Add("contact", ",\"source\":{\"kind\":\"enemy_body_contact\",\"actor\":" +
                        __instance.GetInstanceID() + "}" + Geometry(collision) +
                        (recordCenters ? ",\"player_center\":" + Point(player.CenterPosition)
                            + ",\"enemy_center\":" + Point(__instance.CenterPosition) : ""), 0);
                }
                catch { Fail("body"); }
            }
            private static void Finalizer(Scope __state, Exception __exception) { Close(__state, __exception); }
        }

        [HarmonyPatch(typeof(Projectile), "OnRigidbodyCollision")]
        private static class Impact
        {
            private static void Prefix(Projectile __instance, CollisionData rigidbodyCollision, out Scope __state)
            {
                __state = null;
                if (!Active) return;
                try
                {
                    if (rigidbodyCollision.OtherRigidbody != player.specRigidbody) return;
                    __state = Push();
                    top.Shot = __instance;
                    top.Geometry = Geometry(rigidbodyCollision);
                }
                catch { Fail("impact"); }
            }
            private static void Finalizer(Scope __state, Exception __exception) { Close(__state, __exception); }
        }

        [HarmonyPatch(typeof(Projectile), "HandleDamage")]
        private static class Bullet
        {
            private static void Prefix(Projectile __instance, PlayerController player, SpeculativeRigidbody rigidbody,
                                       PixelCollider hitPixelCollider, out Scope __state)
            {
                __state = null;
                if (!Active) return;
                try
                {
                    if (player != DamageProbe.player || rigidbody != player.specRigidbody) return;
                    __state = Push();
                    top.Shot = __instance;
                    Scope parent = top.Parent;
                    string boxes = parent != null && parent.Shot == __instance && parent.Geometry != null
                        ? parent.Geometry : ",\"player_box\":" + Box(hitPixelCollider) + ",\"source_box\":null";
                    top.Caller = Add("projectile", Source(__instance) + boxes, 0);
                }
                catch { Fail("projectile"); }
            }
            private static void Finalizer(Scope __state, Exception __exception) { Close(__state, __exception); }
        }

        // Patch the implementation rather than relying on the small ApplyDamage wrapper not being inlined.
        [HarmonyPatch(typeof(HealthHaver), "ApplyDamageDirectional")]
        private static class Apply
        {
            private static void Prefix(HealthHaver __instance, out Scope __state)
            {
                __state = null;
                if (!Active) return;
                try
                {
                    // Keep intervening non-player calls on the stack to avoid borrowing their caller.
                    if (__instance != health && top == null) return;
                    __state = Push();
                    if (__instance != health) return;
                    top.Call = ++call;
                    top.Hp = health.GetCurrentHealth();
                    top.Armor = health.Armor;
                    Scope outer = top.Parent;
                    if (outer == null || outer.Caller == null) return;
                    // Only a top-level source (or a bullet immediately inside its own impact).
                    if (outer.Parent != null && (outer.Parent.Parent != null ||
                        outer.Parent.Geometry == null || outer.Parent.Shot != outer.Shot)) return;
                    if (outer.Caller.Call != 0) { Fail("multiple_calls"); return; }
                    outer.Caller.Call = top.Call;
                }
                catch { Fail("apply"); }
            }
            private static void Finalizer(Scope __state, Exception __exception) { Close(__state, __exception); }
        }

        private static void Changed(float hp, float max)
        {
            if (Active && hp != lastHp) Fail("untracked_hp");
        }

        private static void Damaged(float hp, float max, CoreDamageTypes types, DamageCategory category, Vector2 dir)
        {
            if (!Active) return;
            try
            {
                if (top == null || top.Call == 0) { Fail("unbound_damage"); return; }
                lastHp = hp;
                Add("damaged", ",\"before\":" + F(top.Hp) + ",\"after\":" + F(hp)
                    + ",\"armor_before\":" + F(top.Armor) + ",\"armor_after\":" + F(health.Armor)
                    + ",\"category\":\"" + category + "\"", top.Call);
                if (hp <= 0 && health.Armor <= 0) Fail("death");
            }
            catch { Fail("damage"); }
        }

        private static void Hit(Projectile p, PlayerController target)
        {
            if (!Active) return;
            try
            {
                if (target != player) return;
                int id = top != null && top.Caller != null && top.Shot == p ? top.Caller.Call : 0;
                Add("hit", Source(p), id);
            }
            catch { Fail("hit"); }
        }

        [HarmonyPatch(typeof(Projectile), "OnSpawned")]
        private static class Spawn { private static void Prefix(Projectile __instance) { Lifetime(__instance, true, false); } }
        [HarmonyPatch(typeof(Projectile), "Start")]
        private static class Start { private static void Prefix(Projectile __instance) { Lifetime(__instance, false, true); } }
        [HarmonyPatch(typeof(Projectile), "OnDespawned")]
        private static class Despawn { private static void Prefix(Projectile __instance) { Lifetime(__instance, false, false); } }
        [HarmonyPatch(typeof(Projectile), "OnDestroy")]
        private static class Destroy { private static void Prefix(Projectile __instance) { Lifetime(__instance, false, false); } }

        internal static void Append(StringBuilder sb, PlayerController target, int seq)
        {
            if (ReferenceEquals(player, null)) return;
            if (target != player || top != null) Fail("boundary");
            sb.Append(",\"damage_probe\":{\"version\":1,\"episode\":").Append(episode)
              .Append(",\"player\":").Append(playerId)
              .Append(",\"reset\":").Append(reset).Append(",\"seq\":").Append(seq)
              .Append(",\"error\":").Append(error == null ? "null" : "\"" + error + "\"")
              .Append(",\"shots\":[").Append(string.Join(",", visible.ToArray())).Append("],\"events\":[");
            for (int i = 0; i < rows.Count; i++)
            {
                if (i != 0) sb.Append(',');
                Row row = rows[i];
                sb.Append("{\"call\":").Append(row.Call == 0 ? "null" : row.Call.ToString(CultureInfo.InvariantCulture))
                  .Append(row.Fields).Append('}');
            }
            sb.Append("]}");
            rows.Clear();
            visible.Clear();
        }
    }
}
