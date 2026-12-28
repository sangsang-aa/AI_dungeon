// Run in a separate CLR process, without the game or a TCP connection.
using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace UnityEngine
{
    public struct Vector2
    {
        public float x,y;
        public Vector2(float u, float v) { x=u; y=v; }
    }
}

namespace EtgGym
{
    internal class PixelCollider
    {
        public int CollisionLayer, Width=16, Height=16;
        public bool Enabled=true, IsTrigger=false, Ignore=false;
        public Vector2 UnitBottomLeft;
        public Vector2 UnitDimensions { get { return new Vector2(Width/16f,Height/16f); } }
        public PixelCollider(int layer,float x,float y)
        {
            CollisionLayer=layer;
            UnitBottomLeft=new Vector2(x,y);
        }
        public bool CanCollideWith(PixelCollider other) { return !Ignore && !other.Ignore; }
    }
    internal class SpeculativeRigidbody
    {
        public bool Temporary=false, Ghost=false;
        public List<PixelCollider> PixelColliders = new List<PixelCollider>();
        public PixelCollider HitboxPixelCollider { get { return PixelColliders[0]; } }
        public bool CanCollideWith(SpeculativeRigidbody other) { return !Temporary && !other.Temporary; }
        public bool IsGhostCollisionException(SpeculativeRigidbody other) { return Ghost; }
    }
    internal class GameActor
    {
        public SpeculativeRigidbody specRigidbody=new SpeculativeRigidbody();
        public Vector2 CenterPosition=new Vector2(10,10);
        public int Id;
        public int GetInstanceID() { return Id; }
    }
    internal class PlayerController : GameActor {}
    internal class AIActor : GameActor {}

    public static class BodyProbeTests
    {
        private static string Snapshot(PlayerController p, AIActor a)
        {
            var sb = new StringBuilder("{\"player\":{\"x\":10,\"y\":10");
            BodyProbe.AppendPlayer(sb,p);
            sb.Append("},\"room\":{\"fixed\":true,\"dims_x\":20,\"dims_y\":20,\"base_x\":0,\"base_y\":0,\"enemies\":[{\"x\":13,\"y\":10,\"vx\":0,\"vy\":0");
            BodyProbe.AppendEnemy(sb,a);
            sb.Append("}]}");
            BodyProbe.AppendVersion(sb);
            return sb.Append('}').ToString();
        }

        public static string Run()
        {
            var output = new StringBuilder();
            var p = new PlayerController { Id=-3 };
            var a = new AIActor { Id=-4, CenterPosition=new Vector2(13,10) };
            var mine=p.specRigidbody.PixelColliders;
            mine.Add(new PixelCollider(0,9.5f,9.5f) { Ignore=true });
            mine.Add(new PixelCollider(1,9.75f,9.5f));
            var b=a.specRigidbody;
            b.PixelColliders.Add(new PixelCollider(2,12.5f,9.5f));
            b.PixelColliders.Add(new PixelCollider(3,9.5f,9.5f) { IsTrigger=true });
            b.PixelColliders.Add(new PixelCollider(3,9.5f,9.5f) { Enabled=false });
            b.PixelColliders.Add(new PixelCollider(3,15.5f,9.5f));
            output.AppendLine(Snapshot(p,a));
            BodyProbe.Begin(p);
            output.AppendLine(Snapshot(p,a));
            b.Temporary=true;
            output.AppendLine(Snapshot(p,a));
            b.Temporary=false;
            b.Ghost=true;
            output.AppendLine(Snapshot(p,a));
            b.Ghost=false;
            b.PixelColliders[0].Width=0;
            output.AppendLine(Snapshot(p,a));
            b.PixelColliders[0].Width=16;
            a.specRigidbody=null;
            output.AppendLine(Snapshot(p,a));
            a.specRigidbody=b;
            BodyProbe.End();
            output.AppendLine(Snapshot(p,a));
            BodyProbe.Begin(p);
            output.AppendLine(Snapshot(new PlayerController(),a));
            output.AppendLine(Snapshot(p,a));
            return output.ToString();
        }
    }
}
