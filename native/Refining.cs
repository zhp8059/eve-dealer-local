namespace Dealer;

internal record Refining(int Basic,int Efficiency,int Ore,int Scrap,decimal Implant,decimal? Standing,Dictionary<int,int>? Skills=null)
{
    internal static Dictionary<string,Dictionary<int,int>> Pilots(string file)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="""
            SELECT c.name,c.character_id,coalesce(k.v,'{}'),coalesce(p.skills,'{}'),coalesce(p.auto_skills,1)
            FROM characters c LEFT JOIN character_profiles p ON p.character_id=c.character_id
            LEFT JOIN kv k ON k.k='skills:'||c.character_id ORDER BY c.name
            """;
        using var r=cmd.ExecuteReader();
        Dictionary<string,Dictionary<int,int>> pilots=[];
        while(r.Read())pilots.Add($"{r[0]} · {r[1]}",Schedule.Levels(r.GetString(2),r.GetString(3),r.GetBoolean(4)));
        return pilots;
    }

    internal decimal Rate(decimal facility,int group,int category,out string note)
    {
        int skill=group switch
        {
            450=>12180,451=>12181,452=>12182,453=>12183,454=>12185,455=>12186,
            456=>12187,457=>12188,458=>12191,459=>12192,460=>12193,461=>12194,
            462=>12195,465 or 903=>18025,467=>12184,468=>12189,469=>12190,
            4029=>56632,4030=>56633,4031=>56631,1884=>46152,1920=>46153,
            1921=>46154,1922=>46155,1923=>46156,_=>category==25?0:12196
        };
        List<string> missing=[];
        int Level(int id,int fallback,string name)
        {
            if(Skills!=null && Skills.TryGetValue(id,out int level))return level;
            if(Skills!=null)missing.Add(name);
            return fallback;
        }
        int basic=Level(3385,Basic,"基础"),eff=Level(3389,Efficiency,"效率");
        int spec=Level(skill,skill==12196?Scrap:Ore,"专精");
        decimal factor=1;
        if(Standing is decimal standing)
        {
            if(standing is <0 or >10 || facility!=50)throw new ArgumentException("NPC 声望需为 0～10 且基础产率为 50%，其他设施请留空。");
            factor-=Math.Max(0,5-standing*.75m)/100;
        }
        decimal rate=Math.Min(100,facility*factor*(1+.03m*basic)*(1+.02m*eff)*(1+.02m*spec)*Implant);
        string kind=skill switch{12196=>"废金属",18025=>"冰矿",0=>"通用矿石",_=>$"矿石 {skill}"};
        note=$"{rate:0.####}% · {kind} · {basic}/{eff}/{spec}";
        if(missing.Count>0)note+=" · 模拟补足 "+string.Join("/",missing);
        return rate;
    }
}
