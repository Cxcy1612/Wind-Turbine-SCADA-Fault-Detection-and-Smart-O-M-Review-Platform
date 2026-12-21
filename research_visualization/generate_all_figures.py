"""在项目目录中重建所有图表。只读原始归档，输出仅限本目录。"""
import argparse
from scripts.census import census
from scripts.overview import overview
from scripts.signals import signals
from scripts.models import compare,optimize
from scripts.early import early
from scripts.supplement import supplement
from scripts.threshold import threshold
from scripts.fusion import fusion
from scripts.acceptance import acceptance
from scripts.retrieval import retrieval
from scripts.publish import publish

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--refresh',action='store_true',help='忽略原始数据行数及选列缓存')
    args=parser.parse_args()
    if args.refresh:
        import os
        os.environ['FIG_REFRESH']='1'
    census(args.refresh)
    for task in [overview,signals,compare,optimize,early,supplement,fusion,retrieval,acceptance,threshold]:
        task()
    publish()

if __name__=='__main__':
    main()
