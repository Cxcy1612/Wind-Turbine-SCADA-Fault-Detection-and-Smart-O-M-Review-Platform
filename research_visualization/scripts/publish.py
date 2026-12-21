"""校验中英文成品、生成总览及逐图来源说明，按白名单打包。"""
from .style import *
from PIL import Image
from zipfile import ZipFile,ZIP_DEFLATED
import xml.etree.ElementTree as ET
def publish():
    if os.getenv('FIG_ONLY'):return
    data=sorted(REG,key=lambda a:a['figure'].split('_')[1])
    assert len(data)==25 and len(set(r['figure'] for r in data))==25
    files=[];mapping=[];audit=[]
    report=['# 风电机组智能运维系统 · 科研图表解读',
      '本图集依据 CARE 三场原始记录、C 场模型归档、检索评估及 20261220_205207_761349_offline_local 验收记录制作。图号后缀用于分开评价任务。综合展示建议按 01、05、06、07、08B、11、09、10、12 的顺序讲述。',
      '## 统计边界',
      '事件、滑动窗口、预警段、检索问题和软件检查使用不同分母。除图 19 的既有运行轨迹外，Agent 部分均采用存档离线验收。没有重新训练、覆盖预测或发送新请求。来源索引中的项目路径与交付文件夹内的相对路径分别以原项目和本图集为基准。',
      '离线检测以正类为异常。F1 = 2TP / (2TP + FP + FN)，正常事件误报率 = FP / (FP + TN)。ROC 使用连续概率。PR 曲线以 AP 概括。图 06 的纵轴在 125 V 以上按对数显示，零值仍保留。图 18 为独立的补充回放，不修改任何已发布指标。']
    for r in data:
        key=r['figure'];id=key.split('_')[1]
        p=ROOT/r['data'];assert p.exists() and p.stat().st_size>40
        files.append(p)
        sources=r['sources'].split(' | ')
        for src in sources:
            mapping.append(dict(figure=key,plot_csv='source_data/'+p.name,source_project_path=src,bytes=(ROOT/src).stat().st_size))
        srcs='、'.join('\x60'+s+'\x60' for s in sources[:4])
        if len(sources)>4:srcs+=f' 等 {len(sources)} 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。'
        use='适合论文的系统验收或案例分析部分，不用作检测准确率证据。' if id in ['11','12','19'] else '适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。' if id in ['09','10','20','18','15','03'] else '适合放入论文，保留图注中的时间范围、样本单位和评估条件。'
        report.extend([f"## 图 {id.upper()}　{r['title']}",f"[中文图](figures/ppt/{key}.png) · [论文 PDF](figures/paper/{key}.pdf) · [数据](source_data/{p.name})",
            r['description'],'**来源文件**　'+srcs,'**读图结论**　'+r['conclusion'],'**限制**　'+r['limitation'],'**面试讲法**　'+r['pitch'],'**论文用途**　'+use])
        for kind,ext in [('ppt','png'),('paper','png'),('paper','pdf'),('paper','svg')]:
            out=BASE/'figures'/kind/(key+'.'+ext)
            assert out.stat().st_size>3000
            if ext=='png':
                with Image.open(out) as im:
                    assert im.size==(3840,2160) and round(im.info['dpi'][0])>=300
                    im.verify()
                test='3840 x 2160, 300 dpi'
            elif ext=='pdf':
                b=out.read_bytes()
                assert b.startswith(b'%PDF') and b.rstrip().endswith(b'%%EOF')
                test='PDF header / EOF'
            else:
                assert ET.parse(out).getroot().tag.endswith('svg')
                test='SVG XML parsed'
            audit.append(dict(path=rel(out),bytes=out.stat().st_size,check=test,passed=True))
            files.append(out)
    report.extend(['## 暂缺的实验与阅读建议',
       '未找到以相同目标、相同标签和一致留场方案训练并在 A、B、C 分别测试的逐样本预测，因此未绘制跨场泛化排名。需要补充留一风场验证、统一传感器映射和各场独立测试预测。三场数据规模图不可替代泛化实验。',
       '检索实验还缺少独立审核后的相关性标注。知识选择覆盖、软件验收和一次历史运行均不能估算真实 API 成功率。ConvAE 长回看需补充严格分离训练、校准、回看期的前瞻评估。'])
    (BASE/'FIGURE_REPORT.md').write_text('\n\n'.join(report)+'\n',encoding='utf-8-sig')
    pd.DataFrame(mapping).to_csv(BASE/'FIGURE_DATA_SOURCES.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(audit).to_csv(BASE/'reports/quality.csv',index=False,encoding='utf-8-sig')
    for kind,name in [('ppt','CONTACT_SHEET.png'),('paper','CONTACT_SHEET_EN.png')]:
        sheet=Image.new('RGB',(5*836+20,5*479+20),'#DDE6EA')
        for j,r in enumerate(data):
            with Image.open(BASE/'figures'/kind/(r['figure']+'.png')) as im:
                im.thumbnail((816,459),Image.Resampling.LANCZOS)
                sheet.paste(im,(20+836*(j%5),20+479*(j//5)))
        sheet.save(BASE/name)
        files.append(BASE/name)
    files.extend([BASE/p for p in ['FIGURE_REPORT.md','FIGURE_DATA_SOURCES.csv','README.md','generate_all_figures.py','requirements.txt','reports/quality.csv','source_data/raw_census.csv']])
    files.extend(sorted((BASE/'scripts').glob('*.py')))
    pack=BASE/'Wind_Research_Figures.zip'
    with ZipFile(pack,'w',compression=ZIP_DEFLATED,compresslevel=5) as z:
        for p in files:z.write(p,'research_visualization/'+p.relative_to(BASE).as_posix())
    with ZipFile(pack) as z:
        assert len(z.namelist())==len(set(z.namelist()))==len(files) and z.testzip() is None
    print('Verified',len(audit),'figure files and',len(files),'ZIP entries',flush=True)
    if os.getenv('FIG_DESKTOP'):
        folder=Path(os.environ['FIG_DESKTOP'])
        for p in [*files,pack]:
            dest=folder/p.relative_to(BASE)
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copy2(p,dest)
            assert dest.stat().st_size==p.stat().st_size
        print('Delivered',folder,flush=True)
