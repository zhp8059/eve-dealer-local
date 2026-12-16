using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

using Microsoft.Win32;

namespace Dealer;

internal record Character(long Id,string Name,string Corporation,long Assets,long Blueprints,string? Scopes)
{
    internal static readonly (string Label,string Scope)[] Permissions=[
        ("个人资产","esi-assets.read_assets.v1"),
        ("个人蓝图","esi-characters.read_blueprints.v1"),
        ("个人工业","esi-industry.read_character_jobs.v1"),
        ("个人技能","esi-skills.read_skills.v1"),
        ("个人订单","esi-markets.read_character_orders.v1"),
        ("个人钱包","esi-wallet.read_character_wallet.v1"),
        ("军团资产","esi-assets.read_corporation_assets.v1"),
        ("军团蓝图","esi-corporations.read_blueprints.v1"),
        ("军团工业","esi-industry.read_corporation_jobs.v1"),
        ("军团建筑","esi-corporations.read_structures.v1"),
        ("军团月矿","esi-industry.read_corporation_mining.v1"),
        ("军团钱包","esi-wallet.read_corporation_wallets.v1")
    ];

    internal string Describe()
    {
        HashSet<string>? granted;
        try { granted=JsonSerializer.Deserialize<HashSet<string>>(Scopes??"null"); }
        catch(JsonException){granted=null;}
        return string.Join(Environment.NewLine,Permissions.Select(p=>
            $"{(granted==null?"未知":granted.Contains(p.Scope)?"已记录":"缺少")}    {p.Label}    {p.Scope}"));
    }

    internal static List<Character> Read(string file)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="""
            SELECT character_id,coalesce(name,''),coalesce(corporation_name,'—'),
              (SELECT count(*) FROM assets WHERE scope='char:'||c.character_id),
              (SELECT count(*) FROM blueprints WHERE scope='char:'||c.character_id),scopes
            FROM characters c ORDER BY name,character_id
            """;
        using var r=cmd.ExecuteReader();
        List<Character> rows=[];
        while(r.Read()) rows.Add(new(r.GetInt64(0),r.GetString(1),r.GetString(2),r.GetInt64(3),r.GetInt64(4),
            r.IsDBNull(5)?null:r.GetString(5)));
        return rows;
    }
}

public partial class Shell
{
    async void ShowCharacters(object sender,RoutedEventArgs e)
    {
        string? file=path;
        if(file==null || file==Sync.Market)
        {
            var dialog=new OpenFileDialog{Title="选择旧版 industry.db 查看角色",Filter="EVE 数据库|*.db;*.sqlite;*.sqlite3"};
            if(dialog.ShowDialog(this)!=true) return;
            file=dialog.FileName;
        }
        CharactersButton.IsEnabled=false;
        try
        {
            var rows=await Task.Run(()=>Character.Read(file));
            if(!IsVisible) return;
            var panel=new DockPanel{Margin=new Thickness(18)};
            var win=new Window{Owner=this,Title="角色管理  ·  只读快照",Content=panel,
                Width=Math.Min(880, SystemParameters.WorkArea.Width),Height=Math.Min(660,SystemParameters.WorkArea.Height),
                WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,
                FontFamily=FontFamily,FontSize=14};
            var note=new TextBlock{Text=rows.Count==0?"此库没有角色记录。请先在原版登录并同步。":
                $"共 {rows.Count} 个角色   ·   选择角色查看已记录权限。实际授权有效性和军团职位尚未在线核验。",
                TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,12)};
            DockPanel.SetDock(note,Dock.Top);
            panel.Children.Add(note);
            var table=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,ItemsSource=rows,SelectionMode=DataGridSelectionMode.Single,
                Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,
                AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=34,HeadersVisibility=DataGridHeadersVisibility.Column,
                GridLinesVisibility=DataGridGridLinesVisibility.None,MaxHeight=220};
            win.SizeChanged+=(_,_)=>table.Height=Math.Clamp(win.ActualHeight*0.32,70,220);
            table.ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader));
            foreach(var (label,key,width) in new[]{("角色","Name",180),("角色 ID","Id",140),("军团","Corporation",220),
                ("资产记录","Assets",120),("蓝图实例","Blueprints",120)})
                table.Columns.Add(new DataGridTextColumn{Header=label,Binding=new Binding(key),Width=width});
            DockPanel.SetDock(table,Dock.Top);
            panel.Children.Add(table);
            var details=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
                Margin=new Thickness(0,12,0,0),Background=Table.Background,Foreground=Table.Foreground,Padding=new Thickness(12)};
            panel.Children.Add(details);
            table.SelectionChanged+=(_,_)=>details.Text=(table.SelectedItem as Character)?.Describe()??"";
            if(rows.Count>0)table.SelectedIndex=0;
            win.ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,"无法查看角色，请选择旧版完整数据库。\n"+ex.Message,"角色管理");}
        finally{CharactersButton.IsEnabled=true;}
    }
}
