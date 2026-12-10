# Проверка ссылок [1], [18], [19], [20] и новая ссылка о simplex

Источник: Crossref REST API (`https://api.crossref.org/works/<DOI>`), 2026-12-10.
Повторить проверку:

```
curl -s https://api.crossref.org/works/10.3390/s26103045
```

| № | В статье | Crossref | Что сделать |
|---|---|---|---|
| [1] | C. E. Pittet et al., Sci. Rep. 16, 6423, 2026, doi 10.1038/s41598-026-37578-9 | совпадает: авторы, название, том 16, статья 6423 | ничего |
| [18] | «Chang et al.», …using environmental perception and VLMs, Sensors 26(10) 3045, doi 10.3390/s26103045 | авторы **Huei-Yung Lin, Yu-Hsiang Fan, Chin-Chen Chang**; название «…Environmental Perception and Vision-Language Models» | исправить авторов и название (ниже) |
| [19] | T. Götzelmann, S. Sommer, P. Karg, Electronics 15(14) 3223, 2026, без DOI | совпадает; DOI **10.3390/electronics15143223** | добавить DOI |
| [20] | R. Liu, P. Slade, «Improving outdoor navigation … smartphone application», Nat. Biomed. Eng., 2026, doi 10.1038/s41551-026-01772-x | DOI верный; полное название «…AI-driven smartphone application **and personalized audio guidance**»; онлайн 24.08.2026, тома и страниц пока нет | дописать название |

Исправленные записи (стиль IEEE):

- [18] H.-Y. Lin, Y.-H. Fan, and C.-C. Chang, “Multimodal navigation system for visually impaired users using environmental perception and vision-language models,” *Sensors*, vol. 26, no. 10, art. no. 3045, 2026, doi: 10.3390/s26103045.
- [19] T. Götzelmann, S. Sommer, and P. Karg, “Privacy-preserving smart glasses navigation through VLM fine-tuning for people with visual impairments,” *Electronics*, vol. 15, no. 14, art. no. 3223, 2026, doi: 10.3390/electronics15143223.
- [20] R. Liu and P. Slade, “Improving outdoor navigation for people with blindness using an AI-driven smartphone application and personalized audio guidance,” *Nat. Biomed. Eng.*, 2026, doi: 10.1038/s41551-026-01772-x.

Не проверено (страница статьи [20] закрыта входом, в Crossref нет
аннотации): в тексте статьи эта система названа **Mobilio**. Там же указано,
что 14 участников прошли маршрут на 13 % быстрее, чем с Google Maps.
Сверьте эти сведения с аннотацией или PDF статьи.

Новая ссылка о simplex-архитектуре (проверена в Crossref: IEEE Software,
том 18, № 4, с. 20–28, 2001):

- L. Sha, “Using simplicity to control complexity,” *IEEE Softw.*, vol. 18, no. 4, pp. 20–28, 2001, doi: 10.1109/MS.2001.936213.
